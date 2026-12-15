Slack v3 Backend
================

This backend lets you connect to the `Slack <https://slack.com/>`__ messaging service using
`err-backend-slackv3 <https://github.com/errbotio/err-backend-slackv3>`__
(`documentation <https://err-backend-slackv3.readthedocs.io/en/latest/>`__). It supports the
`Slack Events API <https://docs.slack.dev/apis/events-api/>`__ via
`Socket Mode <https://docs.slack.dev/apis/events-api/using-socket-mode/>`__ (recommended),
the Events API via HTTP Request URLs, and the legacy Real Time Messaging (RTM) API.

.. warning::
   Slack discontinued support for legacy custom bots on March 31, 2025, disabled creation of new
   classic apps, and urges users to move away from the legacy RTM API to modern Slack apps using
   the Events API or Socket Mode. See Slack's official announcements on
   `legacy custom bots and classic apps deprecation <https://docs.slack.dev/changelog/2024-09-legacy-custom-bots-classic-apps-deprecation/>`__
   and `RTM API deprecation <https://docs.slack.dev/changelog/2021-10-rtm-start-to-stop/>`__.

   If you are upgrading from a legacy Slack bot or RTM setup, see
   `Migrating from Legacy Slack Bots / RTM`_.

To select this backend, set ``BACKEND = 'SlackV3'`` in your ``config.py``. You can verify that
the backend is available by running ``errbot --list``.

Installation
------------

Recommended: Install via pip
^^^^^^^^^^^^^^^^^^^^^^^^^^^^

The easiest way to install Errbot with the SlackV3 backend is via the ``slack`` extra inside a
Python virtual environment (adjust ``/opt/errbot`` to match your setup):

.. code-block:: bash

    python3 -m venv /opt/errbot/virtualenv
    source /opt/errbot/virtualenv/bin/activate
    pip install "errbot[slack]"
    mkdir -p /opt/errbot
    cd /opt/errbot
    errbot --init

Because ``errbot-backend-slackv3`` registers itself as a Python entry point, you do not need to
set ``BOT_EXTRA_BACKEND_DIR`` when installing with ``pip``.

Alternative: Install from source
^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^

If you prefer to install ``err-backend-slackv3`` from a local git checkout:

.. code-block:: bash

    source /opt/errbot/virtualenv/bin/activate
    git clone --depth 1 https://github.com/errbotio/err-backend-slackv3.git
    pip install ./err-backend-slackv3

Configure ``config.py``
^^^^^^^^^^^^^^^^^^^^^^^

Edit ``/opt/errbot/config.py`` to select the ``SlackV3`` backend and supply your Slack credentials:

.. code-block:: python

    BACKEND = "SlackV3"

    # For Socket Mode (recommended):
    BOT_IDENTITY = {
        "token": "xoxb-YOUR-BOT-TOKEN-HERE",      # Bot User OAuth Token
        "app_token": "xapp-YOUR-APP-TOKEN-HERE",  # App-Level Token (enables Socket Mode)
    }

    # Or, for Events API with an HTTP Request URL instead of Socket Mode:
    # BOT_IDENTITY = {
    #     "token": "xoxb-YOUR-BOT-TOKEN-HERE",
    #     "signing_secret": "<hexadecimal signing secret>",
    # }

Connection Methods
------------------

``SlackV3`` automatically detects which Slack protocol to use based on the OAuth scopes associated
with your ``token`` and which keys are configured in ``BOT_IDENTITY``:

1. **Events API with Socket Mode (Recommended)**
   Used automatically when ``token`` is a modern OAuth v2 Bot User OAuth Token (``xoxb-...``) and
   ``app_token`` (``xapp-...``) is set in ``BOT_IDENTITY``. Socket Mode communicates over an
   outbound WebSocket connection, so you do not need to expose a public HTTPS endpoint. See
   `Using Socket Mode <https://docs.slack.dev/apis/events-api/using-socket-mode/>`__ and
   `Python Slack SDK: Socket Mode <https://docs.slack.dev/tools/python-slack-sdk/socket-mode/>`__.

   .. note::
      There is no separate ``BOT_SOCKET_MODE`` option in Errbot or ``SlackV3``; providing
      ``app_token`` in ``BOT_IDENTITY`` is what enables Socket Mode. ``signing_secret`` is not
      needed when using Socket Mode.

2. **Events API with Request URLs (HTTP)**
   Used automatically when ``token`` is a modern OAuth v2 token, ``app_token`` is **not** set, and
   ``signing_secret`` is set in ``BOT_IDENTITY``. Slack sends events via HTTP POST requests to
   Errbot's ``/slack/events`` endpoint, which must be reachable from the public internet over
   HTTPS with a valid TLS certificate. See the
   `Slack Events API documentation <https://docs.slack.dev/apis/events-api/>`__ and
   `Verifying requests from Slack <https://docs.slack.dev/authentication/verifying-requests-from-slack/>`__.

3. **Legacy OAuth v1 with Real Time Messaging (RTM) API (Deprecated)**
   Used automatically only when the token's OAuth scopes are a subset of legacy scopes:

   .. code-block:: text

       "apps"
       "bot"
       "bot:basic"
       "client"
       "files:write:user"
       "identify"
       "post"
       "read"

   Slack does not allow legacy bot tokens to use the Events API, and modern granular-scope Slack
   apps cannot use RTM. See
   `Python Slack SDK: RTM Client <https://docs.slack.dev/tools/python-slack-sdk/rtm/>`__.

Setting up a Slack App
----------------------

Create or open your app at `api.slack.com/apps <https://api.slack.com/apps>`__ and configure the
following settings. For details on Slack tokens, see
`Types of tokens <https://docs.slack.dev/authentication/tokens/>`__.

1. Enable Socket Mode and Generate an App-Level Token (Recommended)
^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^

If you are using Socket Mode:

1. Navigate to **Settings -> Socket Mode** and toggle **Enable Socket Mode** ON.
2. When prompted (or under **Settings -> Basic Information -> App-Level Tokens**), click
   **Generate Token and Scopes**, give it a name, and add the
   `connections:write <https://docs.slack.dev/reference/scopes/connections.write/>`__ scope.
3. Copy the generated App-Level Token (``xapp-...``) and set it as ``app_token`` in
   ``BOT_IDENTITY``.

If you are using Events API Request URLs instead of Socket Mode, skip Socket Mode and copy the
**Signing Secret** from **Settings -> Basic Information -> App Credentials** into
``signing_secret`` in ``BOT_IDENTITY``.

2. Add Bot Token OAuth Scopes
^^^^^^^^^^^^^^^^^^^^^^^^^^^^^

Navigate to **Features -> OAuth & Permissions**, scroll to **Scopes -> Bot Token Scopes**, and
add the scopes your bot needs (see `Slack Permission Scopes <https://docs.slack.dev/reference/scopes/>`__).

**Core scopes** (required for receiving/sending messages and resolving users and channels):

- `chat:write <https://docs.slack.dev/reference/scopes/chat.write/>`__: Send, update, and delete messages.
- `channels:history <https://docs.slack.dev/reference/scopes/channels.history/>`__: Receive messages in public channels the bot is in (required for ``message.channels``).
- `groups:history <https://docs.slack.dev/reference/scopes/groups.history/>`__: Receive messages in private channels the bot is in (required for ``message.groups``).
- `im:history <https://docs.slack.dev/reference/scopes/im.history/>`__: Receive direct messages sent to the bot (required for ``message.im``).
- `mpim:history <https://docs.slack.dev/reference/scopes/mpim.history/>`__: Receive messages in group direct messages the bot is in (required for ``message.mpim``).
- `channels:read <https://docs.slack.dev/reference/scopes/channels.read/>`__,
  `groups:read <https://docs.slack.dev/reference/scopes/groups.read/>`__,
  `im:read <https://docs.slack.dev/reference/scopes/im.read/>`__,
  `mpim:read <https://docs.slack.dev/reference/scopes/mpim.read/>`__:
  Look up channel/conversation details and membership.
- `im:write <https://docs.slack.dev/reference/scopes/im.write/>`__,
  `mpim:write <https://docs.slack.dev/reference/scopes/mpim.write/>`__:
  Open direct message and group DM conversations (used for private replies and notifications).
- `users:read <https://docs.slack.dev/reference/scopes/users.read/>`__: Look up user and bot profiles.
- `team:read <https://docs.slack.dev/reference/scopes/team.read/>`__: Look up workspace domain information when resolving user profiles.

**Optional scopes** (add as needed by your plugins):

- `users:read.email <https://docs.slack.dev/reference/scopes/users.read.email/>`__: Read user email addresses.
- `reactions:read <https://docs.slack.dev/reference/scopes/reactions.read/>`__,
  `reactions:write <https://docs.slack.dev/reference/scopes/reactions.write/>`__:
  Receive reaction events and add/remove emoji reactions.
- `files:write <https://docs.slack.dev/reference/scopes/files.write/>`__: Upload files via streams (``send_stream_request``).
- `channels:join <https://docs.slack.dev/reference/scopes/channels.join/>`__,
  `channels:manage <https://docs.slack.dev/reference/scopes/channels.manage/>`__,
  `groups:write <https://docs.slack.dev/reference/scopes/groups.write/>`__:
  Join, leave, create, archive, or update topics/purposes for channels.

3. Subscribe to Bot Events
^^^^^^^^^^^^^^^^^^^^^^^^^^

Navigate to **Features -> Event Subscriptions** and toggle **Enable Events** ON. This is
required even when using Socket Mode, because it determines which events Slack sends over the
Socket Mode WebSocket. (If using HTTP Request URLs instead of Socket Mode, also configure and
verify your ``https://<your-host>/slack/events`` Request URL here.)

Expand **Subscribe to bot events** and add the message events your bot should listen to (see
`Slack Events Reference <https://docs.slack.dev/reference/events/>`__):

- `message.channels <https://docs.slack.dev/reference/events/message.channels/>`__: Messages posted in public channels the bot is a member of.
- `message.groups <https://docs.slack.dev/reference/events/message.groups/>`__: Messages posted in private channels the bot is a member of.
- `message.im <https://docs.slack.dev/reference/events/message.im/>`__: Direct messages sent to the bot.
- `message.mpim <https://docs.slack.dev/reference/events/message.mpim/>`__: Messages posted in group direct messages the bot is a member of.

Optional events supported by ``SlackV3``:

- `reaction_added <https://docs.slack.dev/reference/events/reaction_added/>`__ and
  `reaction_removed <https://docs.slack.dev/reference/events/reaction_removed/>`__:
  Trigger Errbot's ``callback_reaction`` handler.
- `member_joined_channel <https://docs.slack.dev/reference/events/member_joined_channel/>`__:
  Trigger Errbot's ``callback_room_joined`` handler when the bot joins a channel.

.. note::
   Without the ``message.*`` event subscriptions, Errbot will connect to Slack without errors but
   will not receive regular prefix commands such as ``!status`` or ``!help``.

   ``SlackV3`` detects ``@mentions`` inside ``message`` events automatically and does not implement
   a separate handler for ``app_mention`` events, so subscribing to ``app_mention`` (or adding the
   ``app_mentions:read`` scope) is unnecessary.

4. Enable Direct Messages in App Home
^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^

To allow users to send direct messages to your bot:

1. Navigate to **Features -> App Home** (see
   `App Home documentation <https://docs.slack.dev/surfaces/app-home/>`__).
2. Under **Show Tabs -> Messages Tab**, ensure **Messages Tab** is enabled and check
   **Allow users to send Slash commands and messages from the messages tab**.

5. Install (or Reinstall) the App to Your Workspace
^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^

Navigate to **Settings -> Install App** and click **Install to Workspace** (or **Reinstall to
Workspace**). Copy the **Bot User OAuth Token** (``xoxb-...``) and set it as ``token`` in
``BOT_IDENTITY``. See
`Installing with OAuth <https://docs.slack.dev/authentication/installing-with-oauth/>`__.

.. important::
   Whenever you add or change OAuth scopes or Event Subscriptions, you **must reinstall the app**
   to your workspace for the changes to take effect.

Example App Manifest
^^^^^^^^^^^^^^^^^^^^

Slack allows configuring scopes, event subscriptions, App Home settings, and Socket Mode with an
`App Manifest <https://docs.slack.dev/app-manifests/configuring-apps-with-app-manifests/>`__.
Below is an example YAML manifest for ``SlackV3`` using Socket Mode:

.. code-block:: yaml

    display_information:
      name: Errbot
      description: Errbot ChatOps bot
      background_color: "#000000"
    features:
      app_home:
        home_tab_enabled: false
        messages_tab_enabled: true
        messages_tab_read_only_enabled: false
      bot_user:
        display_name: Errbot
        always_online: true
    oauth_config:
      scopes:
        bot:
          - channels:history
          - channels:manage
          - channels:read
          - chat:write
          - groups:history
          - groups:read
          - groups:write
          - im:history
          - im:read
          - im:write
          - mpim:history
          - mpim:read
          - mpim:write
          - reactions:read
          - reactions:write
          - team:read
          - users:read
          - users:read.email
    settings:
      event_subscriptions:
        bot_events:
          - member_joined_channel
          - message.channels
          - message.groups
          - message.im
          - message.mpim
          - reaction_added
          - reaction_removed
      interactivity:
        is_enabled: false
      org_deploy_enabled: false
      socket_mode_enabled: true
      token_rotation_enabled: false

After creating or updating your app from this manifest, generate an App-Level Token (``xapp-...``)
with the ``connections:write`` scope under **Settings -> Basic Information -> App-Level Tokens**
and install/reinstall the app to your workspace.

Bot Admins
----------

Slack uniquely identifies users by their User ID (``U...``) rather than display name. Update your
Errbot configuration accordingly so administrator ACLs match properly:

- ``BOT_ADMINS`` must use plain-text Slack User IDs (for example, ``BOT_ADMINS = ("U0123456789",)``).
  You can find a user's ID from their Slack profile (click **More -> Copy member ID**) or by
  sending ``!whoami`` to the bot (check the ``person`` field).
- ``BOT_ADMINS_NOTIFICATIONS`` must use Slack's mention format ``<@U0123456789>`` so Errbot can
  initiate direct messages to bot administrators.

Migrating from Legacy Slack Bots / RTM
--------------------------------------

If your bot previously used Errbot's removed built-in ``Slack`` backend or a legacy Slack custom
bot / RTM token, the most common issue after switching to ``SlackV3`` is that the bot connects
successfully yet ignores commands such as ``!status``.

What Changed
^^^^^^^^^^^^

- **Legacy RTM API:** The bot opened a persistent WebSocket and automatically received all
  messages from channels it was a member of, filtering for ``BOT_PREFIX`` (``!``) locally.
- **Modern Events API / Socket Mode:** Slack only delivers events your Slack App explicitly
  subscribes to. Simply authenticating and joining a channel is not enough — your app must
  subscribe to the ``message.*`` bot events and have the corresponding ``*:history`` OAuth scopes.
- **Recommended path — Socket Mode:** For most Errbot deployments,
  `Socket Mode <https://docs.slack.dev/apis/events-api/using-socket-mode/>`__ is the easiest
  migration target because it uses an outbound WebSocket (similar to RTM) and does not require
  exposing a public HTTPS endpoint.

Step-by-Step Migration
^^^^^^^^^^^^^^^^^^^^^^

1. **Install SlackV3:** Install ``errbot-backend-slackv3`` (for example,
   ``pip install "errbot[slack]"``) and confirm ``SlackV3`` appears in ``errbot --list``.

2. **Create and configure a modern Slack App** at
   `api.slack.com/apps <https://api.slack.com/apps>`__ following `Setting up a Slack App`_:

   - Enable **Socket Mode** and generate an App-Level Token (``xapp-...``) with the
     ``connections:write`` scope.
   - Add the required **Bot Token Scopes** (``chat:write``, ``channels:history``,
     ``groups:history``, ``im:history``, ``mpim:history``, ``channels:read``, ``groups:read``,
     ``im:read``, ``mpim:read``, ``im:write``, ``mpim:write``, ``users:read``, ``team:read``,
     plus any optional scopes your plugins need).
   - Enable **Event Subscriptions** and subscribe to the ``message.*`` bot events
     (``message.channels``, ``message.groups``, ``message.im``, ``message.mpim``).
   - Enable the **Messages Tab** (including allowing users to send messages) under **App Home** if
     users DM your bot.
   - **Install** (or **Reinstall**) the app to your workspace and copy the new Bot User OAuth Token
     (``xoxb-...``).

3. **Update config.py:**

   .. code-block:: python

       BACKEND = "SlackV3"
       BOT_IDENTITY = {
           "token": "xoxb-YOUR-BOT-TOKEN-HERE",
           "app_token": "xapp-YOUR-APP-LEVEL-TOKEN-HERE",
       }
       BOT_ADMINS = ("U0123456789",)  # Plain Slack User ID, not @username

   Remove any legacy ``BACKEND = "Slack"`` setting. You do not need to set ``signing_secret`` when
   using Socket Mode, and there is no ``BOT_SOCKET_MODE`` option — setting ``app_token`` enables
   Socket Mode automatically.

4. **Invite the bot to your channels:** Invite the new Slack App's bot user to every public and
   private channel where you want it to respond (for example, ``/invite @YourBot``). Bots only
   receive channel ``message.*`` events for channels they have joined.

5. **Restart Errbot and check the logs:** Restart Errbot and send ``!status`` in a channel the bot
   is in or via DM. If the bot does not respond, set ``BOT_LOG_LEVEL = logging.DEBUG`` in
   ``config.py``, restart, and inspect the logs:

   - Confirm you see ``Using Events API - Socket mode client.`` at startup.
   - When sending a command, confirm a ``Received event`` log entry appears. If no event arrives,
     verify your ``message.*`` Event Subscriptions, confirm the app was reinstalled after saving
     changes, and verify the bot is a member of the channel.
   - If the ``message`` event arrives in logs but Errbot does not react, verify ``BOT_PREFIX``,
     ``BOT_ALT_PREFIXES``, and ``BOT_ADMINS`` in ``config.py``.

Migration Checklist
^^^^^^^^^^^^^^^^^^^

- ``errbot-backend-slackv3`` is installed and ``BACKEND = "SlackV3"`` is set in ``config.py``.
- ``BOT_IDENTITY`` contains both ``token`` (``xoxb-...``) and ``app_token`` (``xapp-...``).
- Socket Mode is enabled and the App-Level Token has the ``connections:write`` scope.
- Required Bot Token Scopes (``chat:write``, ``*:history``, ``*:read``, ``im:write``,
  ``users:read``, ``team:read``, etc.) are added.
- Event Subscriptions are enabled with ``message.channels``, ``message.groups``,
  ``message.im``, and ``message.mpim`` subscribed.
- App Home **Messages Tab** allows users to send messages (for DMs).
- The Slack App was installed/reinstalled to the workspace after making scope/event changes.
- ``BOT_ADMINS`` uses Slack User IDs (``U...``) and ``BOT_ADMINS_NOTIFICATIONS`` uses
  ``<@U...>``.
- The bot user has been invited to the relevant channel(s).
- Errbot has been restarted and verified against debug logs if needed.
