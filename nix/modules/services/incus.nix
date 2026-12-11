{ config, lib, ... }:

{
  config = lib.mkIf config.virtualisation.incus.enable {
    virtualisation.incus = {
      ui.enable = true;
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
