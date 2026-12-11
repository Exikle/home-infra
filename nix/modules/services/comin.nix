{ config, lib, ... }:

{
  options.homelab.comin.repository = lib.mkOption {
    type = lib.types.str;
    description = "SSH URL of the infrastructure repository.";
  };

  config = lib.mkIf config.services.comin.enable {
    services.comin = {
      hostname = config.networking.hostName;
      repositorySubdir = "nix";
      remotes = [{
        name = "origin";
        url = config.homelab.comin.repository;
        branches.main.name = "main";
        auth.username = "git";
        auth.ssh_deploy_key_path = "/var/lib/comin/deploy-key";
        auth.ssh_known_hosts_path = "/etc/ssh/ssh_known_hosts";
      }];
    };
  };
}
