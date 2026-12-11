{ lib, pkgs, ... }:
let
  forgejoApproval = "/var/lib/forgejo-cutover-approved";
  forgejoThemes = import ./forgejo-themes.nix { inherit lib pkgs; };
  gitSshdConfig = pkgs.writeText "sshd-git.conf" ''
    AddressFamily inet
    ListenAddress 10.10.99.24:22
    HostKey /var/lib/forgejo-hostkeys/ssh_host_ed25519_key
    HostKey /var/lib/forgejo-hostkeys/ssh_host_ecdsa_key
    HostKey /var/lib/forgejo-hostkeys/ssh_host_rsa_key
    PidFile /run/sshd-git.pid
    AllowUsers git
    AuthenticationMethods publickey
    PasswordAuthentication no
    KbdInteractiveAuthentication no
    PermitRootLogin no
    UsePAM yes
    AllowTcpForwarding no
    X11Forwarding no
    AllowAgentForwarding no
    AllowStreamLocalForwarding no
    PermitTunnel no
    PermitTTY no
    AcceptEnv GIT_PROTOCOL
    AuthorizedKeysFile /var/lib/forgejo/.ssh/authorized_keys
    SetEnv PATH=${lib.makeBinPath [ pkgs.git pkgs.openssh pkgs.coreutils ]}:/run/current-system/sw/bin
  '';
in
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
    interfaces."br-lab".ipv4.addresses = [
      { address = "10.10.99.204"; prefixLength = 24; }
      { address = "10.10.99.24"; prefixLength = 24; }
    ];
    defaultGateway = {
      address = "10.10.99.1";
      interface = "br-lab";
    };
    nameservers = [ "10.10.99.1" ];
    firewall = {
      interfaces."br-lab".allowedTCPPorts = [ 8443 ];
      extraInputRules = ''
        iifname "br-lab" ip daddr 10.10.99.24 ip saddr { 10.10.99.101, 10.10.99.102, 10.10.99.103, 10.10.99.201, 10.10.99.202, 10.10.99.203 } tcp dport 3000 accept
      '';
    };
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
    listenAddresses = [{ addr = "10.10.99.204"; port = 22; }];
    settings = {
      DenyUsers = [ "git" ];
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
    database = {
      type = "postgres";
      createDatabase = false;
      name = "forgejo";
      user = "forgejo";
      socket = "/run/postgresql";
    };
    lfs.enable = true;
    lfs.contentDir = "/var/lib/forgejo/data/lfs";
    settings = {
      DEFAULT = {
        APP_NAME = "Forgejo";
        APP_SLOGAN = "Beyond coding. We Forge.";
      };
      actions.LOG_RETENTION_DAYS = 90;
      authorized_integration.ALLOWED_DOMAINS = "kritika.dcunha.io";
      cache = {
        ADAPTER = "twoqueue";
        INTERVAL = 60;
        ITEM_TTL = "16h";
      };
      "cron.cleanup_offline_runners".ENABLED = true;
      "cron.cleanup_packages" = { RUN_AT_START = false; };
      "cron.delete_old_actions" = {
        ENABLED = true;
        OLDER_THAN = "8760h";
      };
      "cron.gc_lfs".ENABLED = true;
      "cron.git_gc_repos" = {
        ENABLED = true;
        SCHEDULE = "@every 168h";
        TIMEOUT = "10m";
      };
      "cron.update_checker".ENABLED = true;
      database = {
        LOG_SQL = false;
        SQLITE_JOURNAL_MODE = "WAL";
      };
      federation.ENABLED = true;
      "git.config" = {
        "user.email" = "admin@dcunha.io";
        "user.name" = "Forgejo";
      };
      indexer = {
        ISSUE_INDEXER_TYPE = "bleve";
        REPO_INDEXER_ENABLED = true;
        REPO_INDEXER_TYPE = "bleve";
      };
      log.MODE = "console";
      mailer.ENABLED = false;
      "markup.sanitizer.align_div" = {
        ELEMENT = "div";
        ALLOW_ATTR = "align";
        REGEXP = "^(left|right|center|justify)$";
      };
      "markup.sanitizer.align_p" = {
        ELEMENT = "p";
        ALLOW_ATTR = "align";
        REGEXP = "^(left|right|center|justify)$";
      };
      oauth2_client = {
        ENABLE_AUTO_REGISTRATION = true;
        USERNAME = "nickname";
      };
      openid = {
        ENABLE_OPENID_SIGNIN = false;
        ENABLE_OPENID_SIGNUP = false;
      };
      picture = {
        DISABLE_GRAVATAR = true;
        ENABLE_FEDERATED_AVATAR = false;
      };
      repository.ENABLE_PUSH_CREATE_USER = true;
      "repository.pull-request".DEFAULT_MERGE_STYLE = "merge";
      "repository.signing" = {
        SIGNING_KEY = "/var/lib/forgejo/.ssh/forgejo_signing.pub";
        SIGNING_NAME = "git.dcunha.io Instance";
        SIGNING_EMAIL = "noreply@git.dcunha.io";
        FORMAT = "ssh";
        INITIAL_COMMIT = "always";
        CRUD_ACTIONS = "pubkey, parentsigned";
        MERGES = "always";
        DEFAULT_TRUST_MODEL = "committer";
      };
      security = {
        LOGIN_REMEMBER_DAYS = 365;
        REVERSE_PROXY_LIMIT = 1;
        REVERSE_PROXY_TRUSTED_PROXIES = "10.10.99.0/24";
      };
      server = {
        APP_DATA_PATH = "/var/lib/forgejo/data";
        DISABLE_SSH = false;
        DOMAIN = "git.dcunha.io";
        HTTP_ADDR = "10.10.99.24";
        HTTP_PORT = 3000;
        OFFLINE_MODE = false;
        ROOT_URL = "https://git.dcunha.io/";
        SSH_DOMAIN = "git.dcunha.io";
        SSH_PORT = 22;
        START_SSH_SERVER = false;
      };
      service = {
        ALLOW_ONLY_EXTERNAL_REGISTRATION = true;
        DEFAULT_ALLOW_CREATE_ORGANIZATION = true;
        DEFAULT_ENABLE_TIMETRACKING = true;
        DEFAULT_KEEP_EMAIL_PRIVATE = false;
        DISABLE_REGISTRATION = false;
        ENABLE_CAPTCHA = false;
        ENABLE_NOTIFY_MAIL = false;
        NO_REPLY_ADDRESS = "noreply.dcunha.io";
        REGISTER_EMAIL_CONFIRM = false;
        REQUIRE_SIGNIN_VIEW = false;
        USERNAME_COOLDOWN_PERIOD = 7;
      };
      session = {
        COOKIE_SECURE = true;
        PROVIDER = "file";
      };
      ui = {
        DEFAULT_THEME = "solarized";
        THEMES = lib.concatStringsSep "," forgejoThemes.names;
      };
      webhook.ALLOWED_HOST_LIST = "external,10.10.99.0/24";
      metrics.ENABLED = true;
      packages.ENABLED = true;
    };
    secrets = {
      metrics.TOKEN = "/var/lib/forgejo-secrets/metrics_token";
      security.PASSWORD_HASH_ALGO = "/var/lib/forgejo-secrets/password_hash_algo";
    };
  };

  systemd.tmpfiles.rules = lib.mapAttrsToList (name: file:
    "L+ /var/lib/forgejo/custom/public/assets/css/theme-${name}.css - - - - ${file}"
  ) forgejoThemes.assets;

  systemd.services = {
    forgejo-announce-address = {
      description = "Announce the Forgejo address on the LAB network";
      wantedBy = [ "multi-user.target" ];
      wants = [ "network-online.target" ];
      after = [ "network-online.target" ];
      serviceConfig = {
        Type = "oneshot";
        ExecStart = "${pkgs.iputils}/bin/arping -U -c 3 -I br-lab -s 10.10.99.24 10.10.99.24";
      };
    };
    forgejo = {
      wantedBy = lib.mkForce [ ];
      requires = [ "postgresql.target" ];
      unitConfig.ConditionPathExists = forgejoApproval;
    };
    forgejo-secrets.unitConfig.ConditionPathExists = forgejoApproval;
    sshd-git = {
      description = "Git-only OpenSSH for Forgejo";
      unitConfig.ConditionPathExists = forgejoApproval;
      serviceConfig = {
        ExecStartPre = "${pkgs.openssh}/bin/sshd -t -f ${gitSshdConfig}";
        ExecStart = "${pkgs.openssh}/bin/sshd -D -e -f ${gitSshdConfig}";
      };
    };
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
    identMap = "forgejo git forgejo";
    authentication = lib.mkBefore "local forgejo forgejo peer map=forgejo";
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
