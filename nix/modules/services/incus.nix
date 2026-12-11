{ config, lib, pkgs, ... }:

{
  config = lib.mkIf config.virtualisation.incus.enable {
    virtualisation.incus = {
      ui.enable = true;
      ui.package =
        let
          version = "26.12.0-alpha";
          archive = pkgs.fetchurl {
            url = "https://github.com/xlmnxp/ixui/releases/download/v${version}/ixui-${version}.zip";
            hash = "sha256-QpTAsw8Fqii9mSxsXxhQjeACi5Gj9lxwc6l/tPHy3PM=";
          };
        in
        pkgs.runCommand "ixui-${version}" { nativeBuildInputs = [ pkgs.unzip ]; } ''
          unzip "${archive}" -d "$out"
        '';
      preseed = {
        storage_pools = [{
          name = "default";
          driver = "btrfs";
          config.source = "/var/lib/incus/storage-pools/default";
        }];
        profiles = [{
          name = "default";
          devices.root = {
            path = "/";
            pool = "default";
            type = "disk";
          };
        }];
      };
    };
  };
}
