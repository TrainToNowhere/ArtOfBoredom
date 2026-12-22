# supplier-sync

Nightly import of the supplier catalogue into the shop.

- Code: `sync/` (`catalog.py` runs the import, `httpclient.py` is our shared HTTP client)
- Settings: `config/sync.ini`
- Tests: `python3 -m unittest`
