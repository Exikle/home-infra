{ config, lib, pkgs, ... }:
let
  cfg = config.homelab.forgejo;
  customDir = config.services.forgejo.customDir;
  githubTheme = import ./github-theme.nix {
    inherit lib pkgs customDir;
    release = cfg.githubTheme;
  };
  gitSshdConfig = pkgs.writeText "sshd-git.conf" ''
    AddressFamily inet
    ListenAddress ${cfg.address}:22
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
  options.homelab.forgejo = {
    address = lib.mkOption {
      type = lib.types.str;
      description = "IPv4 address for Forgejo HTTP and Git SSH.";
    };
    bridge = lib.mkOption {
      type = lib.types.str;
      description = "Bridge on which to announce the Forgejo address.";
    };
    packageShare = lib.mkOption {
      type = lib.types.str;
      description = "NFS source for Forgejo packages.";
    };
    githubTheme = lib.mkOption {
      type = lib.types.attrsOf (lib.types.submodule {
        options = {
          version = lib.mkOption { type = lib.types.str; };
          sha256 = lib.mkOption { type = lib.types.str; };
        };
      });
      default = {
        base = {
          version = "2.0.1";
          sha256 = "993465346534d6fae898442fa1288296f7d429a6eb5397a6d910782eb19d5c20";
        };
        templates = {
          version = "2.0.1";
          sha256 = "d3234797c3ff58c68601abaa2fb92184c5e09a0d80ab64845027a8e1679c5a88";
        };
        wording = {
          version = "2.0.1";
          sha256 = "03034415bb9248e0efc1e0efd97e6b79c3dc7ed10462b966a916affa6e8f63db";
        };
      };
      description = "Pinned release and hash of each GitHub theme archive.";
    };
  };

  config = lib.mkIf config.services.forgejo.enable {
    services.openssh.settings.DenyUsers = [ "git" ];

    fileSystems."/var/lib/forgejo/data/packages" = {
      device = cfg.packageShare;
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
        database.LOG_SQL = false;
        federation.ENABLED = true;
        "git.config" = {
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
          FORMAT = "ssh";
          INITIAL_COMMIT = "always";
          CRUD_ACTIONS = "pubkey, parentsigned";
          MERGES = "always";
          DEFAULT_TRUST_MODEL = "committer";
        };
        security = {
          LOGIN_REMEMBER_DAYS = 365;
          REVERSE_PROXY_LIMIT = 1;
        };
        server = {
          APP_DATA_PATH = "/var/lib/forgejo/data";
          DISABLE_SSH = false;
          HTTP_ADDR = cfg.address;
          HTTP_PORT = 3000;
          OFFLINE_MODE = false;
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
          REGISTER_EMAIL_CONFIRM = false;
          REQUIRE_SIGNIN_VIEW = false;
          USERNAME_COOLDOWN_PERIOD = 7;
        };
        session = {
          COOKIE_SECURE = true;
          PROVIDER = "file";
        };
        ui = {
          DEFAULT_THEME = "github-auto";
          THEMES = "github-auto,github-light,github-dark,github-soft-dark";
        };
        metrics.ENABLED = true;
        packages.ENABLED = true;
      };
      secrets = {
        metrics.TOKEN = "/var/lib/forgejo-secrets/metrics_token";
        security.PASSWORD_HASH_ALGO = "/var/lib/forgejo-secrets/password_hash_algo";
      };
    };

    environment.etc."forgejo-github-theme".source = githubTheme;
    systemd.tmpfiles.packages = [ githubTheme ];

    systemd.services = {
      forgejo-announce-address = {
        description = "Announce the Forgejo address on the LAB network";
        wantedBy = [ "multi-user.target" ];
        wants = [ "network-online.target" ];
        after = [ "network-online.target" ];
        serviceConfig = {
          Type = "oneshot";
          ExecStart = "${pkgs.iputils}/bin/arping -U -c 3 -I ${cfg.bridge} -s ${cfg.address} ${cfg.address}";
        };
      };
      forgejo = {
        restartTriggers = [ githubTheme ];
        requires = [ "postgresql.target" ];
        wants = [ "network-online.target" ];
        after = [ "network-online.target" ];
      };
      sshd-git = {
        description = "Git-only OpenSSH for Forgejo";
        wantedBy = [ "multi-user.target" ];
        wants = [ "network-online.target" ];
        after = [ "network-online.target" ];
        serviceConfig = {
          ExecStartPre = "${pkgs.openssh}/bin/sshd -t -f ${gitSshdConfig}";
          ExecStart = "${pkgs.openssh}/bin/sshd -D -e -f ${gitSshdConfig}";
          Restart = "on-failure";
          RestartSec = "5s";
        };
      };
    };
  };
}
