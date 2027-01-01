{ config, lib, pkgs, ... }:

{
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
        external_labels.cluster = config.networking.hostName;
      };
      scrape_configs = lib.mapAttrsToList (job: port: {
        job_name = job;
        static_configs = [{
          targets = [ "127.0.0.1:${toString port}" ];
          labels.instance = config.networking.hostName;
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
        "VL-Extra-Fields:cluster=${config.networking.hostName}"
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
}
