# Model Risk Gate - install for judges

**[Install Model Risk Gate (Jira + Confluence)](https://developer.atlassian.com/console/install/426a883d-ab2a-4a14-ab2d-d629e6ee0fc1?signature=AYABeKWDP5wWD2DF8UfhDAex%2F4cAAAADAAdhd3Mta21zAEthcm46YXdzOmttczp1cy13ZXN0LTI6NzA5NTg3ODM1MjQzOmtleS83MDVlZDY3MC1mNTdjLTQxYjUtOWY5Yi1lM2YyZGNjMTQ2ZTcAuAECAQB4CxqLTo9l4lqXuFjNim1xJM%2Bp%2F3TVP9xHS2BrU5DRRucBUvxhJUBzKQ3H6tBbEPjxUQAAAH4wfAYJKoZIhvcNAQcGoG8wbQIBADBoBgkqhkiG9w0BBwEwHgYJYIZIAWUDBAEuMBEEDGBzej4QUNKHfg2HuQIBEIA7tc436GslB470XJ434CinJZgq9FRmzLd4CrO3w1Owr33j%2BB%2FHXSxCB%2Bj8tuQaGzF0bUaeB8xK6NUlQlYAB2F3cy1rbXMAS2Fybjphd3M6a21zOmV1LXdlc3QtMTo3MDk1ODc4MzUyNDM6a2V5LzQ2MzBjZTZiLTAwYzMtNGRlMi04NzdiLTYyN2UyMDYwZTVjYwC4AQICAHi9bVMAkme4qVQX1fQHo6ePw3H40A7cGfz7yrmSfBWMXgHbMxRpc5wygLDjf9RRIvlqAAAAfjB8BgkqhkiG9w0BBwagbzBtAgEAMGgGCSqGSIb3DQEHATAeBglghkgBZQMEAS4wEQQMn41dGIX4Iptry7LzAgEQgDvw9PQ7im3PjwlMZ1PIOxLf57xtI5b2hE9s7Fdq8lYGmtciGOFBESNEz6yuH1yNmY%2BSBKWBtT5LIu2trAAHYXdzLWttcwBLYXJuOmF3czprbXM6dXMtZWFzdC0xOjcwOTU4NzgzNTI0MzprZXkvNmMxMjBiYTAtNGNkNS00OTg1LWI4MmUtNDBhMDQ5NTJjYzU3ALgBAgIAeDYASx0XCjkny4iLV6vz%2BKtEGSGT6kdt0QRpkn6D%2FlVEAe%2BTSqA9lNjxg57xClMK3c4AAAB%2BMHwGCSqGSIb3DQEHBqBvMG0CAQAwaAYJKoZIhvcNAQcBMB4GCWCGSAFlAwQBLjARBAwH4i%2BD362idK5q4QwCARCAO7YpTusg1mylbYBV2fOI9AgJjvzhjVDh%2F3Mhyt1uBp9EXuGmlFviaA9OWXulnvOqfac%2FUveYknZW50toAgAAAAAMAAAQAAAAAAAAAAAAAAAAACOb1qr2ZaVMp13QCPbhPZD%2F%2F%2F%2F%2FAAAAAQAAAAAAAAAAAAAAAQAAADL5Ez%2FFi4OVwiurk19SRyuaEmJkVm5H9yaXGK3jQw1FM%2BA0DWwt%2Fmj8u7pr%2Fakpo0g1I84sVnRT6RvgmwrvCr9wRSg%3D&product=jira&product=confluence)**

Demo video: https://youtu.be/-g7hQcaMNbg

- **Judge setup (about 3 minutes):**
  1. Open the installation link, pick your site and click **Install**. The link installs the app on Jira and
     Confluence together. If your site lists only Jira, open the link again and choose Confluence.
  2. Jira **Settings > Apps > Model Risk Gate setup**. Leave the keys as `MRM` or choose your own, then click
     **Set up with synthetic demo data** and wait until every row says Done.
  3. **Apps > Model Risk Gate** opens the dashboard.
  4. Open **MRM-1** and try **Approve**: blocked, with the finding named.
  5. Open **Counterparty PD Scorecard v2** (MRM-18 with the default key; setup made you its owner) and try **Approve**: blocked, because an owner
     cannot approve their own model.
  6. Open **MRM-15** and approve: it passes, and an approval record appears in the panel and as a comment.
  7. **Rovo Chat > Model Risk Validation Agent** and use the three conversation starters. Say "Yes, publish it" and
     confirm the review card to create the draft page.
  - Requirements: Jira + Confluence admin; Rovo enabled for step 7 (if your test site has no Rovo, the agent is
    shown working end to end at 1:42-3:14 of the video). If the key `MRM` is already used by one of your
    projects or spaces, setup stops and asks for a different key; it changes nothing of yours. All data is
    fictional. Whoever runs setup is added to the Model Validators role; manage it in Project settings > People.

Privacy policy: [PRIVACY.md](PRIVACY.md)
