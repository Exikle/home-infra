{ config, lib, pkgs, ... }:
let
  apps = config.homelab.postgresql.appDatabases;
  names = lib.attrNames apps;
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

  config = lib.mkIf config.services.postgresql.enable {
    services.postgresql = {
      package = pkgs.postgresql_19;
      settings.listen_addresses = lib.mkForce "";
      ensureDatabases = names;
      ensureUsers = map (name: {
        inherit name;
        ensureDBOwnership = true;
      }) names;
      identMap = lib.concatMapStringsSep "\n" (name: "${name} ${apps.${name}} ${name}") names;
      authentication = lib.mkBefore (lib.concatMapStringsSep "\n" (name: "local ${name} ${name} peer map=${name}") names);
    };

    services.postgresqlBackup = {
      enable = true;
      compression = "zstd";
    };
  };
}
