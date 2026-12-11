{ lib, pkgs, ... }:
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
    nftables.enable = true;
    vlans."eno1.1099" = {
      id = 1099;
      interface = "eno1";
    };
    vlans."eno1.1152" = {
      id = 1152;
      interface = "eno1";
    };
    bridges."br-lab".interfaces = [ "eno1.1099" ];
    bridges."br-iot".interfaces = [ "eno1.1152" ];
    interfaces."br-lab".ipv4.addresses = [{
      address = "10.10.99.204";
      prefixLength = 24;
    }];
    defaultGateway = {
      address = "10.10.99.1";
      interface = "br-lab";
    };
    nameservers = [ "10.10.99.1" ];
    firewall.interfaces."br-lab".allowedTCPPorts = [ 8443 ];
  };
  boot.kernel.sysctl = {
    "net.bridge.bridge-nf-call-iptables" = 0;
    "net.bridge.bridge-nf-call-ip6tables" = 0;
    "net.bridge.bridge-nf-call-arptables" = 0;
  };
  systemd.network.networks."40-eno1".networkConfig = {
    IPv6AcceptRA = false;
    LinkLocalAddressing = "no";
  };
  systemd.network.networks."40-br-lab".ipv6AcceptRAConfig.UseDNS = false;
  systemd.network.networks."40-eno1.1099".networkConfig = {
    IPv6AcceptRA = false;
    LinkLocalAddressing = "no";
  };
  systemd.network.networks."40-eno1.1152" = {
    networkConfig = {
      IPv6AcceptRA = false;
      LinkLocalAddressing = "no";
    };
    linkConfig.RequiredForOnline = "no";
  };
  systemd.network.networks."40-br-iot" = {
    matchConfig.Name = "br-iot";
    networkConfig = {
      IPv6AcceptRA = false;
      LinkLocalAddressing = "no";
    };
    linkConfig.RequiredForOnline = "no";
  };

  virtualisation.incus = {
    enable = true;
    ui.enable = true;
    preseed = {
      config."core.https_address" = "[::]:8443";
      config."oidc.issuer" = "https://sso.dcunha.io";
      config."oidc.client.id" = "403495345817912128";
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

  users.users.exikle = {
    isNormalUser = true;
    extraGroups = [ "wheel" "incus-admin" ];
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

  fileSystems."/var/lib/forgejo/data/packages" = {
    device = "10.10.99.100:/mnt/atlas/forgejo-packages";
    fsType = "nfs";
    options = [ "nfsvers=4.2" "x-systemd.automount" "noauto" "_netdev" ];
  };

  users.groups.git.gid = 112;
  users.users.git = {
    isSystemUser = true;
    uid = 103;
    group = "git";
    home = "/var/lib/forgejo";
    useDefaultShell = true;
  };

  services.forgejo = {
    enable = true;
    package = pkgs.forgejo;
    user = "git";
    group = "git";
    stateDir = "/var/lib/forgejo";
    repositoryRoot = "/var/lib/forgejo/data/forgejo-repositories";
    database.type = "sqlite3";
    database.path = "/var/lib/forgejo/data/forgejo.db";
    lfs.enable = true;
    lfs.contentDir = "/var/lib/forgejo/data/lfs";
    settings = {
      database.SQLITE_JOURNAL_MODE = "WAL";
      repository.ENABLE_PUSH_CREATE_USER = true;
      server = {
        APP_DATA_PATH = "/var/lib/forgejo/data";
        DISABLE_SSH = false;
        DOMAIN = "git.dcunha.io";
        HTTP_PORT = 3000;
        OFFLINE_MODE = false;
        ROOT_URL = "https://git.dcunha.io/";
        SSH_DOMAIN = "git.dcunha.io";
        SSH_PORT = 22;
        START_SSH_SERVER = false;
      };
      metrics.ENABLED = true;
      packages.ENABLED = true;
    };
    secrets = {
      metrics.TOKEN = "/var/lib/forgejo-secrets/metrics_token";
      security.PASSWORD_HASH_ALGO = "/var/lib/forgejo-secrets/password_hash_algo";
    };
  };

  systemd.services.forgejo = {
    wantedBy = lib.mkForce [ ];
    unitConfig.ConditionPathExists = "/var/lib/forgejo-cutover-approved";
  };

  services.postgresql = {
    enable = true;
    package = pkgs.postgresql_19;
    settings.listen_addresses = lib.mkForce "";
    ensureDatabases = [ "forgejo" ];
    ensureUsers = [{
      name = "forgejo";
      ensureDBOwnership = true;
    }];
  };

  services.postgresqlBackup = {
    enable = true;
    compression = "zstd";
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
