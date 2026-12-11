{ config, lib, pkgs, ... }:
let
  apps = config.homelab.postgresql.appDatabases;
  clients = config.homelab.postgresql.networkClients;
  networkNames = lib.attrNames clients;
  names = lib.attrNames apps;
  networkEnabled = clients != { };
  postgres = config.services.postgresql;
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

  config = lib.mkIf postgres.enable {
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

    systemd.services = lib.mkIf networkEnabled {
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
    };

    services.postgresqlBackup = {
      enable = true;
      compression = "zstd";
    };
  };
}
