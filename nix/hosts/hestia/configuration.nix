{
  imports = [
    ./disk-config.nix
    ./hardware-configuration.nix
  ];

  nixpkgs.hostPlatform = "x86_64-linux";
  system.stateVersion = "26.11";
  nix.settings.experimental-features = [ "nix-command" "flakes" ];

  nix.gc = {
    automatic = true;
    dates = "weekly";
    options = "--delete-older-than 14d";
  };

  boot.loader.systemd-boot.enable = true;
  boot.loader.systemd-boot.configurationLimit = 10;
  boot.loader.efi.canTouchEfiVariables = true;
  hardware.enableRedistributableFirmware = true;

  networking = {
    hostName = "hestia";
    useDHCP = false;
    useNetworkd = true;
    vlans."eno1.1099" = {
      id = 1099;
      interface = "eno1";
    };
    interfaces."eno1.1099".ipv4.addresses = [{
      address = "10.10.99.204";
      prefixLength = 24;
    }];
    defaultGateway = {
      address = "10.10.99.1";
      interface = "eno1.1099";
    };
    nameservers = [ "10.10.99.1" ];
  };
  systemd.network.networks."40-eno1".networkConfig = {
    IPv6AcceptRA = false;
    LinkLocalAddressing = "no";
  };

  users.users.exikle = {
    isNormalUser = true;
    extraGroups = [ "wheel" ];
    openssh.authorizedKeys.keys = [
      "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIEBUi7VNoe7FM+UZclUnPidc94GKejxzgadCfAbuFDtR"
    ];
  };
  security.sudo.wheelNeedsPassword = false;

  services.openssh = {
    enable = true;
    settings = {
      AuthenticationMethods = "publickey";
      PasswordAuthentication = false;
      KbdInteractiveAuthentication = false;
      PermitRootLogin = "no";
    };
  };

  services.btrfs.autoScrub.enable = true;
  services.tailscale.enable = true;

  programs.ssh.knownHosts."git.dcunha.io" = {
    hostNames = [ "git.dcunha.io" "10.10.99.24" ];
    publicKey = "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIENsylRvLHensFKSdMwiVL5JcyerrLMy/ifvd1J2VHgE";
  };

  services.comin = {
    enable = true;
    hostname = "hestia";
    repositorySubdir = "nix";
    remotes = [{
      name = "origin";
      url = "ssh://git@10.10.99.24/Exikle/home-infra.git";
      branches.main.name = "main";
      auth.username = "git";
      auth.ssh_deploy_key_path = "/var/lib/comin/deploy-key";
      auth.ssh_known_hosts_path = "/etc/ssh/ssh_known_hosts";
    }];
  };
}
