name: iStawka Snajper

on:
  schedule:
    - cron: '*/15 * * * *'
  workflow_dispatch:

permissions:
  contents: write

jobs:
  run-snajper:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4

      - uses: actions/setup-python@v5
        with:
          python-version: '3.11'

      - name: Instalacja zaleznosci
        run: pip install curl_cffi requests

      - name: Skanowanie OLX
        env:
          DISCORD_WEBHOOK: ${{ secrets.DISCORD_WEBHOOK }}
          DISCORD_WEBHOOK_DELIVERY: ${{ secrets.DISCORD_WEBHOOK_DELIVERY }}
        run: python snajper.py

      - name: Zapisanie sprawdzonych ogloszen
        run: |
          git config user.name "iStawka Bot"
          git config user.email "bot@istawka.local"
          git add seen.json
          git diff --staged --quiet || git commit -m "Aktualizacja seen.json"
          git push
