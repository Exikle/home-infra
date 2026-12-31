# chaski on Artemis takes the Slack payload and sends it to Pushover.
resource "truenas_alert_service" "chaski" {
  name  = "chaski"
  level = "WARNING"
  attributes = jsonencode({
    type = "Slack"
    url  = "https://alertmanager.dcunha.io/hooks/truenas"
  })
}
