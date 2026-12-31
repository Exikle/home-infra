{ config, lib, pkgs, ... }:
let
  apps = config.homelab.postgresql.appDatabases;
  clients = config.homelab.postgresql.networkClients;
  networkNames = lib.attrNames clients;
  names = lib.attrNames apps;
  networkEnabled = clients != { };
  postgres = config.services.postgresql;
  exporter = config.services.prometheus.exporters.postgres;
  exporterQueries = (pkgs.formats.yaml { }).generate "postgres-exporter-queries.yaml" {
    pg_wal_archive = {
      query = ''
        SELECT count(*) AS ready_files,
          coalesce(extract(epoch FROM now() - min(modification)), 0) AS oldest_ready_age_seconds
        FROM pg_ls_archive_statusdir() WHERE name LIKE '%.ready'
      '';
      metrics = [
        { ready_files = { usage = "GAUGE"; description = "WAL files waiting to be archived"; }; }
        { oldest_ready_age_seconds = { usage = "GAUGE"; description = "Age of the oldest WAL file waiting to be archived, or 0"; }; }
      ];
    };
  };
  barman = config.homelab.postgresql.barman;
  barmanEnv = "/var/lib/postgresql-secrets/barman.env";
  barmanTarget = [
    "--cloud-provider" "aws-s3"
    "--endpoint-url" barman.endpoint
    "--addressing-style" "path"
  ];
  barmanDest = [ "s3://${barman.bucket}/" "pg19" ];
in
{
  options.homelab.postgresql.appDatabases = lib.mkOption {
    type = lib.types.attrsOf lib.types.str;
    default = { };
    description = ''
      Map of database names to system users. Each database gets a role of the
      same name. The system user can connect as that role through the local socket.
    '';
  };

  options.homelab.postgresql.networkClients = lib.mkOption {
    type = lib.types.attrsOf (lib.types.strMatching "[0-9.]+/[0-9]+");
    default = { };
    description = ''
      Map of database and role names to allowed IPv4 source CIDRs.
      Each role owns its database and uses SCRAM password authentication.
      Store its password in /var/lib/postgresql-secrets/<name>.
    '';
  };

  options.homelab.postgresql.barman = {
    bucket = lib.mkOption {
      type = lib.types.nullOr lib.types.str;
      default = null;
      description = ''
        Garage bucket for WAL archiving and daily base backups with barman-cloud.
        Null turns them off. The S3 key is read from ${barmanEnv}.
      '';
    };
    endpoint = lib.mkOption {
      type = lib.types.str;
      default = "https://garage.dcunha.io";
      description = "S3 endpoint for the barman bucket.";
    };
  };

  config = lib.mkIf postgres.enable (lib.mkMerge [ {
    assertions = map (name: {
      assertion = builtins.match "[a-z_][a-z0-9_]*" name != null && !(builtins.hasAttr name apps);
      message = "PostgreSQL network client ${name} must have a simple SQL identifier distinct from socket apps.";
    }) networkNames;

    services.postgresql = {
      package = pkgs.postgresql_19;
      settings.listen_addresses = lib.mkIf (!networkEnabled) (lib.mkForce "");
      ensureDatabases = names ++ networkNames;
      ensureUsers = map (name: {
        inherit name;
        ensureDBOwnership = true;
      }) (names ++ networkNames);
      identMap = lib.concatMapStringsSep "\n" (name: "${name} ${apps.${name}} ${name}") names;
      authentication = lib.mkBefore (lib.concatStringsSep "\n" (
        map (name: "local ${name} ${name} peer map=${name}") names
        ++ map (name: "host ${name} ${name} ${clients.${name}} scram-sha-256") networkNames
      ));
    };

    systemd.services = lib.mkMerge [ (lib.mkIf networkEnabled {
      postgresql = {
        wants = [ "network-online.target" ];
        after = [ "network-online.target" ];
      };
      postgresql-network-passwords = {
        wantedBy = [ "postgresql-setup.service" ];
        requires = [ "postgresql-setup.service" ];
        after = [ "postgresql-setup.service" ];
        partOf = [ "postgresql-setup.service" ];
        serviceConfig = {
          Type = "oneshot";
          RemainAfterExit = true;
          User = "postgres";
          LoadCredential = map (name: "${name}:/var/lib/postgresql-secrets/${name}") networkNames;
        };
        path = [ postgres.finalPackage ];
        environment.PGPORT = toString postgres.settings.port;
        script = lib.concatMapStrings (name: ''
          password=$(<"$CREDENTIALS_DIRECTORY/${name}")
          if [[ ! "$password" =~ ^[0-9a-f]{64}$ ]]; then
            echo 'Invalid PostgreSQL password file for ${name}' >&2
            exit 1
          fi
          printf '%s\n%s\n' "$password" "$password" | psql -X -d postgres -v ON_ERROR_STOP=1 \
            -c "SET password_encryption = 'scram-sha-256'" -c '\password ${name}'
        '') networkNames;
      };
    }) {
      # Not ensureUsers: that changes postgresql-setup, and its restart stops PostgreSQL and Forgejo.
      postgresql-exporter-role = {
        description = "PostgreSQL role for the metrics exporter";
        after = [ "postgresql.target" ];
        wantedBy = [ "prometheus-postgres-exporter.service" ];
        before = [ "prometheus-postgres-exporter.service" ];
        serviceConfig = {
          Type = "oneshot";
          RemainAfterExit = true;
          Restart = "on-failure";
          RestartSec = "30s";
          User = "postgres";
        };
        path = [ postgres.finalPackage ];
        environment.PGPORT = toString postgres.settings.port;
        script = ''
          psql -X -d postgres -v ON_ERROR_STOP=1 <<'SQL'
          SELECT 'CREATE ROLE "${exporter.user}" LOGIN'
          WHERE NOT EXISTS (SELECT FROM pg_roles WHERE rolname = '${exporter.user}') \gexec
          GRANT pg_monitor TO "${exporter.user}";
          SQL
        '';
      };
    } ];

    services.postgresqlBackup = {
      enable = true;
      compression = "zstd";
    };

    services.prometheus.exporters.postgres = {
      enable = true;
      listenAddress = "127.0.0.1";
      dataSourceName = "user=${exporter.user} database=postgres host=/run/postgresql sslmode=disable";
      extraFlags = [ "--extend.query-path=${exporterQueries}" ];
    };
  } (lib.mkIf (barman.bucket != null) {
    services.postgresql.settings = {
      archive_mode = "on";
      archive_command = lib.escapeShellArgs (
        [ "${pkgs.barman}/bin/barman-cloud-wal-archive" ] ++ barmanTarget ++ [ "--gzip" ] ++ barmanDest
      ) + " %p";
      archive_timeout = "5min";
    };

    systemd.services.postgresql.serviceConfig.EnvironmentFile = "-${barmanEnv}";

    systemd.services.postgresql-barman-backup = {
      description = "barman-cloud base backup and retention for PostgreSQL";
      requires = [ "postgresql.service" ];
      after = [ "postgresql.service" "network-online.target" ];
      wants = [ "network-online.target" ];
      serviceConfig = {
        Type = "oneshot";
        User = "postgres";
        EnvironmentFile = barmanEnv;
      };
      script = ''
        ${lib.escapeShellArgs ([ "${pkgs.barman}/bin/barman-cloud-backup" ] ++ barmanTarget ++ [ "--gzip" "--immediate-checkpoint" "--host" "/run/postgresql" ] ++ barmanDest)}
        ${lib.escapeShellArgs ([ "${pkgs.barman}/bin/barman-cloud-backup-delete" ] ++ barmanTarget ++ [ "--retention-policy" "RECOVERY WINDOW OF 14 DAYS" ] ++ barmanDest)}
      '';
    };

    systemd.timers.postgresql-barman-backup = {
      wantedBy = [ "timers.target" ];
      timerConfig = {
        OnCalendar = "*-*-* 00:30:00";
        Persistent = true;
      };
    };
  }) ]);
}
