# webhook-relay

Forwards shop events (orders, refunds, stock changes) to the webhook endpoints of our partners.

- Code: `relay/` (`deliver.py` sends one event, `httpclient.py` is our shared HTTP client)
- Settings: `config/relay.ini`
- Tests: `python3 -m unittest`
