{ config, lib, pkgs, ... }:

{
  config = lib.mkIf config.virtualisation.incus.enable {
    virtualisation.incus = {
      ui.enable = true;
      ui.package =
        let
          tag = "v26.12.5-alpha";
          version = lib.removePrefix "v" tag;
          archive = pkgs.fetchurl {
            url = "https://github.com/xlmnxp/ixui/releases/download/${tag}/ixui-${version}.zip";
            sha256 = "6d5344083e1e89f1c2ba1c969921fb4754ffacbdabff88ccf9c3cbf9ebb1a456";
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
