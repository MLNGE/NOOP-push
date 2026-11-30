# NOOP Push for Home Assistant

<img src="custom_components/noop_push/brand/logo.png" alt="NOOP Push logo" width="160">

[Support this project](https://buymeacoffee.com/timgerr)

NOOP Push receives health data from the [NOOP app](https://github.com/ryanbr/noop)
and creates Home Assistant sensors for heart rate, steps, sleep, Charge,
Effort, calories, battery, and other supported metrics.

- Data is sent one way from the app to Home Assistant.
- The receiver uses a bearer token for authentication.
- Use an HTTPS address that the phone can reach.
- The integration stores the latest received data in Home Assistant.

## Installation

### 1. Add the repository to HACS

1. Open **HACS → Integrations**.
2. Select the **⋮** menu in the top-right corner.
3. Select **Custom repositories**.
4. Enter:

   ```text
   https://github.com/MLNGE/NOOP-push
   ```

5. Select **Integration** as the category.
6. Click **Add**.

### 2. Install the integration

1. Search for **NOOP Push** in HACS.
2. Open it and click **Download**.
3. Restart Home Assistant.
4. Go to **Settings → Devices & services → Add integration**.
5. Search for **NOOP Push** and complete the setup.
6. Choose the data streams and create an authentication token.

Use the same authentication token in Home Assistant and the NOOP app.

### 3. Configure local push in NOOP

In the NOOP app, open **Self-hosted push** and enter:

- Endpoint URL: `https://your-home-assistant.example.com/api/noop/push`
- Authentication token: use the same token configured in Home Assistant

The endpoint must end with `/api/noop/push`.

![NOOP self-hosted push settings](noop-settings.jpeg)

Tap **Save destination**, then **Test connection**. After the connection
succeeds, enable local push in the app.

The entities will appear under the NOOP Push device in Home Assistant as data
arrives. They are grouped by name into Live, Daily, Sleep, and Battery
categories within that device. Daily Rest is calculated locally from the
received sleep duration, efficiency, deep sleep, and REM sleep values using
the NOOP scoring formula.

## Data storage

Home Assistant keeps the latest value per entity. Append streams (`hrSample`,
`battery`) are pruned to the configured **Append retention (days)** and capped
at 2,000 recent rows, so a frequent sender cannot grow the integration store
without bound. Replacement streams keep one stored row per day or sleep
session. Pruning runs at startup, as soon as the store reaches 10,000 rows,
and otherwise at most every five minutes while data arrives.
