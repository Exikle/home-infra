let
  adminAddress = "10.10.99.204";
  forgejoAddress = "10.10.99.24";
  forgejoDomain = "git.dcunha.io";
  haosSource = "10.10.99.25/32";
  labBridge = "br-lab";
  artemisNodes = "10.10.99.101, 10.10.99.102, 10.10.99.103, 10.10.99.201, 10.10.99.202, 10.10.99.203";
in
{ config, lib, pkgs, ... }:
{
  imports = [
    ./disk-config.nix
    ./hardware-configuration.nix
    ../../modules/common
    ../../modules/networking
    ../../modules/services/comin.nix
    ../../modules/services/forgejo
    ../../modules/services/incus.nix
    ../../modules/services/postgresql.nix
    ../../modules/services/pushover.nix
  ];

  nixpkgs.hostPlatform = "x86_64-linux";
  system.stateVersion = "26.11";

  boot.kernelPackages = pkgs.linuxPackages_7_3;
  boot.loader.systemd-boot.enable = true;
  boot.loader.efi.canTouchEfiVariables = true;
  hardware.enableRedistributableFirmware = true;

  homelab.networking = {
    trunkInterface = "eno1";
    primaryBridge = labBridge;
    bridges = {
      ${labBridge} = {
        vlanId = 1099;
        ipv4Addresses = [
          { address = adminAddress; prefixLength = 24; }
          { address = forgejoAddress; prefixLength = 24; }
        ];
      };
      br-iot.vlanId = 1152;
    };
  };

  systemd.services.eno1-offload = {
    description = "Turn off TSO and GSO on eno1";
    wantedBy = [ "multi-user.target" ];
    bindsTo = [ "sys-subsystem-net-devices-eno1.device" ];
    after = [ "sys-subsystem-net-devices-eno1.device" ];
    serviceConfig = {
      Type = "oneshot";
      RemainAfterExit = true;
      ExecStart = "${pkgs.ethtool}/bin/ethtool -K eno1 tso off gso off";
    };
  };

  networking = {
    hostName = "hestia";
    defaultGateway = {
      address = "10.10.99.1";
      interface = labBridge;
    };
    nameservers = [ "10.10.99.1" ];
    firewall = {
      interfaces.${labBridge}.allowedTCPPorts = [ 8443 ];
      extraInputRules = ''
        iifname "${labBridge}" ip daddr ${forgejoAddress} ip saddr { ${artemisNodes} } tcp dport 3000 accept
        iifname "${labBridge}" ip daddr ${adminAddress} ip saddr ${haosSource} tcp dport 5432 accept
      '';
    };
  };

  users.users.exikle.extraGroups = [ "incus-admin" ];
  services.openssh.listenAddresses = [{ addr = adminAddress; port = 22; }];

  virtualisation.incus = {
    enable = true;
    preseed.config = {
      "core.https_address" = "[::]:8443";
      "oidc.issuer" = "https://sso.dcunha.io";
      "oidc.client.id" = "403495345817912128";
    };
  };

  homelab.forgejo = {
    address = forgejoAddress;
    bridge = labBridge;
    packageShare = "10.10.99.100:/mnt/atlas/forgejo-packages";
  };
  services.forgejo = {
    enable = true;
    settings = {
      authorized_integration.ALLOWED_DOMAINS = "kritika.dcunha.io";
      "git.config"."user.email" = "admin@dcunha.io";
      "repository.signing" = {
        SIGNING_NAME = "${forgejoDomain} Instance";
        SIGNING_EMAIL = "noreply@${forgejoDomain}";
      };
      security.REVERSE_PROXY_TRUSTED_PROXIES = "10.10.99.0/24";
      server = {
        DOMAIN = forgejoDomain;
        ROOT_URL = "https://${forgejoDomain}/";
        SSH_DOMAIN = forgejoDomain;
      };
      service.NO_REPLY_ADDRESS = "noreply.dcunha.io";
      webhook.ALLOWED_HOST_LIST = "external,10.10.99.0/24";
    };
  };

  services.postgresql = {
    enable = true;
    settings.listen_addresses = lib.mkForce adminAddress;
  };
  homelab.postgresql = {
    appDatabases.forgejo = "git";
    barman.bucket = "hestia-barman";
    networkClients.homeassistant = haosSource;
  };

  homelab.pushover.failureServices = [
    "btrfs-scrub@"
    "comin"
    "forgejo"
    "incus"
    "nix-gc"
    "postgresql"
    "postgresql-barman-backup"
    "postgresqlBackup"
    "sshd-git"
  ];

  services.prometheus.exporters = {
    node = {
      enable = true;
      enabledCollectors = [ "systemd" ];
      extraFlags = [ "--collector.systemd.unit-include=.+[.](service|timer)" ];
    };
    smartctl.enable = true;
  };

  services.vmagent = {
    enable = true;
    remoteWrite.url = "https://vmsingle.dcunha.io/api/v1/write";
    extraArgs = [
      "-httpListenAddr=127.0.0.1:8429"
      "-remoteWrite.maxDiskUsagePerURL=1GB"
    ];
    prometheusConfig = {
      global = {
        scrape_interval = "30s";
        external_labels.cluster = "hestia";
      };
      scrape_configs = lib.mapAttrsToList (job: port: {
        job_name = job;
        static_configs = [{
          targets = [ "127.0.0.1:${toString port}" ];
          labels.instance = "hestia";
        }];
      }) {
        comin = 4243;
        node-exporter = 9100;
        postgres-exporter = 9187;
        smartctl-exporter = 9633;
      };
    };
  };

  services.journald.upload = {
    enable = true;
    settings.Upload = {
      URL = "https://logs.dcunha.io:443/insert/journald";
      Header = [
        "VL-Extra-Fields:cluster=hestia"
        "VL-Stream-Fields:cluster,_HOSTNAME,SYSLOG_IDENTIFIER"
      ];
      ServerKeyFile = "-";
      ServerCertificateFile = "-";
      TrustedCertificateFile = "/etc/ssl/certs/ca-certificates.crt";
    };
  };
  systemd.services.systemd-journal-upload.restartTriggers = [
    config.environment.etc."systemd/journal-upload.conf".source
  ];
  # Without a saved position, the uploader sends the whole journal and can overload VictoriaLogs.
  systemd.services.systemd-journal-upload.preStart = ''
    state="$STATE_DIRECTORY/state"
    initialized="$STATE_DIRECTORY/initialized"
    if ! grep -qs '^LAST_CURSOR=.' "$state"; then
      if [ -e "$initialized" ]; then
        echo "The saved position is lost. See .agents/references/hestia.md, section Logs." >&2
        exit 1
      fi
      cursor="$(journalctl --quiet --lines=1 --output=json --output-fields=__CURSOR | ${lib.getExe pkgs.jq} -er .__CURSOR)"
      echo "LAST_CURSOR=$cursor" > "$state"
    fi
    touch "$initialized"
  '';

  programs.ssh.knownHosts.${forgejoDomain} = {
    hostNames = [ forgejoDomain forgejoAddress ];
    publicKey = "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIENsylRvLHensFKSdMwiVL5JcyerrLMy/ifvd1J2VHgE";
  };
  services.comin.enable = true;
  homelab.comin.repository = "ssh://git@${forgejoAddress}/Exikle/home-infra.git";
}
