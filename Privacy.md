# Privacy Policy

**Effective date: 2026-12-22**

This policy explains what personal data **Michel·le** (the "Bot"), a Discord bot, processes, why, with whom it is shared, and how long it is kept. It also covers the Bot's web dashboard.

## 1. Who is responsible

The instance of Michel·le described here is run by **LightD31** (the "Operator"). Contact: **michel.f40ls@wholeakedmyemail.fr**.

Michel·le is open-source software. Anyone can run their own copy, and a copy run by someone else is that person's responsibility, not the Operator's.

Michel·le is made of modules. A Discord server's administrators choose which modules are enabled in their server and how they are configured. Most of what follows only applies in servers where the module concerned is enabled.

## 2. Data the Bot receives from Discord

Like any Discord bot, Michel·le receives, for the servers it is in:

- the server's members: their Discord ID, username, display name, avatar and roles;
- messages in the channels it can see, including their text, in order to run its features. Examples are counting activity for XP, moderation filters, keyword replies, and the context for AI answers;
- reactions, voice-channel presence (used for voice XP) and scheduled events;
- the commands you run, and the buttons and menus you use.

The Bot does **not** store message text in general. It stores only what a feature needs, as listed in section 3.

## 3. Data stored by the Bot

Data is stored in the Bot's own database, separately for each server. Data from direct messages (Secret Santa run in a group DM, for example) goes into a shared database. The table below is complete for the modules shipped with the Bot.

| Feature | What is stored |
|---|---|
| Welcome | When a server shows the "👋 Souhaiter la bienvenue" button under a welcome message: the newcomer's ID and the IDs of the members who clicked it, so the message can name them. Kept 7 days. A server may also give newcomers a role and send them the welcome by direct message; nothing is stored for those. |
| Member directory | Discord ID, username and display name of each member of each server, kept up to date. Used to show names on leaderboards and in the dashboard. |
| XP & levels | Per member: XP, level, message count and last activity time. A log of each XP gain (time, amount, and whether it came from a message or voice activity), kept 400 days; older gains are summed per member, month and source, and the log entries deleted. No message text. Where the server uses seasons, the top 10 of each finished season (member and XP), posted as a podium. |
| Birthdays | The date you register (the year only if you give it), whether to hide the year, and your time zone (Europe/Paris unless you choose another). |
| Reminders | The reminder text, its time and recurrence, and who should receive it. For a reminder made from a message ("⏰ Me le rappeler"), a link to that message; not its text. |
| Polls | A public poll is a Discord poll: Discord keeps it and its votes, the Bot stores nothing. For an anonymous or ranked poll, the poll, its options and each participant's vote (an anonymous poll stores the votes but does not display who voted for what). |
| Giveaways | The giveaway (with the role or XP level it may require), who started it, and its participants and winners. Entering means clicking its "Participer" button; the participants can be listed in that message. Checking an XP level reads the level the XP system already keeps. |
| Suggestions | The suggestion's title and text, its author, the votes cast (by member), its discussion thread and the moderators' decision and reason (with who decided), which its author also receives by direct message. For a suggestion made from a message, a link to that message. |
| Moderation | Infractions (warning, timeout, kick, ban): the member, the moderator, the reason, the date and the duration. Messages caught by automatic filters are deleted; the infraction is recorded. Reports of a message ("🚩 Signaler"): which message and channel, its author, who reported it, their reason and the date, and how the moderators handled it (who, and the case). The message's text is not stored: the report's card in the moderators' channel quotes it, so Discord keeps that copy. Who reported a message is shown to the moderators only. |
| Starboard | Which messages were reposted to the starboard and their reaction counts. The repost itself is a message in the server, so a copy of the original text and images is kept by Discord. A message from a channel not every member can see is not reposted to a starboard they all can, unless the server's administrators allow it. |
| Reaction roles | The role menus (roles, labels, their style and limit, and who created them). A menu still being built with `/menu-roles creer` is kept in memory only, for 15 minutes. |
| Tricount (shared expenses) | Groups, who created them and their members, expenses (amount, description, category, payer, who recorded it and who shares it), recurring expenses and reimbursements between members. A member who leaves a group still appears in its balance until they have settled up. |
| Secret Santa | The organiser, the participants, the draw results (who gives to whom) and the pairs that must not be drawn together. The draw results are stored unencrypted, readable by the Operator, and shown to the server's administrators who ask for them (`/secretsanta reveler`, or the dashboard, which records who looked). Your wish list if you write one, and, for a session whose gifts are posted, when you marked your gift sent and the one you were given received. Anonymous messages between a Santa and their recipient are passed on by direct message and not stored; a message you report is sent to the session's organiser, with who sent it. |
| Playlist (Spotify, YouTube, Deezer) | The tracks of the server's playlist, with who added them, and the date each removed track left it; votes on tracks, by member; where the server's administrators turn on members' streaks, who had voted before a vote was extended, and the number of votes in a row you took part in, worked out from these when you vote and shown to you alone. For a track put to the vote, who proposed it, until the vote closes. The times at which you asked to be reminded of the daily vote. Server administrators may also link members to their Spotify account and to a first name shown instead of their Discord name. |
| AI answers (`/demander (/ask)`, mentions) | Comparisons of answers: the question, the answers, the asker's and each voter's IDs, and the votes. Daily usage counters per member, used to enforce limits. See section 5. |
| Book club ("Confrérie") | Submitted drafts and their authors. |
| "Feur" replies | Per member: how many times the Bot answered them. Each answer is also dated, with the member, for a week, so the Gazette can name the feur of the week. |
| Badges (succès, where enabled) | The badges you won (a starboard post, voice time, playlist tracks, a suggestion implemented, a year on the server, "feur" answers) and the day you won each. They are worked out every hour from what the modules above already keep and from the date you joined the server, given by Discord; nothing else is counted. They show in `/succes`, on `/profil`, in your dashboard space and next to your name in the server's XP leaderboard (including its public page, where the server publishes one). A new badge may be announced in a channel chosen by the server's administrators, naming you without a notification. |
| Profile (`/profil`), weekly Gazette and agenda (`/agenda`) | Nothing new: they show what the modules above already keep and the server already shows (level, season XP, starboard posts, playlist tracks, suggestions, giveaways won, the day and month of a birthday, never the year). The Gazette also names the members who joined the server that week, from Discord. The Bot keeps only the date and message of each Gazette it posted. The agenda lists the coming days (Discord's scheduled events, birthdays by day and month, giveaways and polls closing, the Secret Santa exchange), never anyone's personal reminders; where the server's administrators chose a channel, it keeps one message there up to date. Members see the same days in their dashboard space. |
| ZUnivers | The ZUnivers username you provide and your reminder settings. |
| Other modules | Notifications (RSS, YouTube, Twitch, game servers, esports, events…) store only their own state, such as the last item posted. This is not personal data. The "🔔 M'avertir" button under a Twitch or YouTube notification gives you a Discord role, or takes it back; the Bot stores nothing for it, Discord keeps your roles. |

Server administrators can also enter configuration that contains personal data, such as members' first names. That configuration is stored in the Bot's configuration file.

## 4. The web dashboard

The dashboard lets server administrators configure the Bot. Every member can also open their own space there ("Mon espace"), on the servers they share with the Bot: their level and rank, their reminders, their birthday, their Tricount balances and a group's expenses (where they can record a repayment they made or received, add an expense, change or delete their own and stop their own recurring ones), the server's Secret Santa (joining, leaving and their wish list), their ZUnivers and Spotify vote reminders, the suggestions they made and the giveaways they entered or won (where they can withdraw from an open one), which they can change there as with the slash commands and buttons. It shows only the signed-in member's own data, on servers they are a member of right now (checked against Discord at least every minute); nothing new is stored for it.

- **Sign-in:** you sign in with Discord (OAuth2, scopes `identify` and `guilds`). The Bot receives your Discord ID, username, display name, avatar and the list of your servers with your permissions in each. It uses these to decide what you may manage.
- **Session:** your session lasts 24 hours. It is stored under a hash of your session cookie, never the cookie itself. The tokens Discord issues at sign-in are discarded straight after.
- **Cookies:** five cookies, all strictly necessary. Every visitor who signs in gets `michel_session` (24 hours, your session) and `oauth_state` (5 minutes, protects the sign-in). An administrator who connects a service account to a server also gets, for that service, `spotify_oauth_state`, `youtube_oauth_state` or `twitch_oauth_state` (10 minutes, protects that connection). There are no advertising or analytics cookies.
- **IP addresses:** they are used in memory to rate-limit sign-in attempts, for about a minute, and are not stored.
- **Changes are logged:** each configuration change and action made through the dashboard (publishing embeds, reloading the Bot's modules, revoking a sanction…) is recorded with the name and Discord ID of whoever made it, in the technical logs and in an audit log kept one year. A server's audit log is shown to every administrator of that server in the dashboard; it names the settings that changed, never their values.
- **Earlier settings:** each time a module's settings are saved from the dashboard, the settings they replace are kept for 90 days, so that the server's administrators can see what changed and put an earlier version back. Passwords and keys are never kept, and neither is who saved. These copies can hold whatever the administrators had written in the settings (message texts, first names, channel and role IDs).
- **Third-party requests:** the dashboard loads images (avatars, server icons) from Discord's CDN, and the charting library from the jsDelivr CDN. These services therefore see your IP address when you use the dashboard.
- **Public statistics pages:** server administrators can publish XP or Spotify statistics at a secret link. Anyone with that link can see the display names of the most active members (overall and, where the server runs seasons, this season), contributors and voters, but no Discord IDs. Votes on an open Spotify poll are only shown once it closes.

## 5. Sharing with third parties

The Operator does not sell personal data. Data is sent to third parties only when you, or a server you are in, use a feature that needs them:

- **Discord**, which hosts the servers, messages and accounts the Bot works with. Its privacy policy applies.
- **AI providers**, for `/demander (/ask)` and replies when the Bot is mentioned: OpenRouter and/or NanoGPT, which forward each request to the developer of the selected model (for example OpenAI, Anthropic, Google or Mistral). Each request sends:
  - the question and the asker's display name;
  - the server and channel names and the date;
  - the text of recent messages in the channel, with their authors' display names (10 by default; server administrators can choose from 0 to 50), and for a mention up to 5 earlier messages of the reply chain. Attachments are not sent;
  - the instructions and server description written by the server's administrators.

  - where the server's administrators turned it on, the text of the weekly Gazette (the display names of the members it lists), to write its opening lines.
  - for `/rattrapage`, in the channels the server's administrators chose for it (and their threads, where they allowed that): the text of the messages since the asker's last one there (200 at most), with their authors' display names, and the asker's display name. The summary is shown to the asker alone and not stored.

  This means **your messages can be sent when someone else asks a question, or asks for a catch-up, in the same channel.** The AI features are off by default: server administrators must enable them, and replies to mentions are a separate option. `/demander` only exists on the servers that enabled them: not in direct messages, nor through a user install. The AI providers process this data under their own terms and policies. Do not share sensitive information in channels where the AI features are used.
- **Spotify:** what you type in the song search, and the playlist changes the Bot makes on the Spotify account that the server's administrators connected.
- **YouTube (Google) and Deezer**, where a server's administrators turn on copies of its playlist: the title, artists and ISRC code of each track in the playlist, to find it on those services, and the copy's changes, made on the YouTube and Deezer accounts the administrators connected. Who added a track is not sent.
- **Notion**, for the book club: drafts and works are kept in a Notion workspace chosen by the server's administrators.
- **A link-shortening service**, where a server's administrators set one up: links in the Bot's posts on that server are replaced by short links.
- **ZUnivers / ZUnivers Ninja:** the ZUnivers username you provide, to fetch your public game data.

### Google user data (YouTube)

A server's administrators can connect a YouTube account so that the Bot keeps a copy of the server's playlist there. The Bot asks Google for permission to manage that YouTube account.

- **Use:** only to read the channel's name and ID, to create the playlist, and to read, add and remove its tracks.
- **Storage:** the channel's name and ID, the playlist's ID and the videos the Bot put in it are kept in the Bot's database. The sign-in tokens Google issues are stored on the Operator's server, readable only by the Bot's account there, and may be included in the encrypted off-site backup.
- **Sharing:** this data is not sold, used for advertising or used to train AI models, and is sent to no one but Google.
- **Deletion:** the tokens are deleted 30 days after the Bot leaves the server, or on request. Access can be withdrawn at any time in the Google account's settings.

The Bot's use of information received from Google APIs adheres to the [Google API Services User Data Policy](https://developers.google.com/terms/api-services-user-data-policy), including its Limited Use requirements.

The Bot also fetches public information (RSS feeds, YouTube, Twitch, game servers, esports and event APIs) without sending any personal data to those services.

## 6. Logs, monitoring and backups

- **Technical logs** record the Bot's activity and errors, including usernames and Discord IDs (for example who ran a command or changed a setting). They are kept on the Operator's server, up to about 100 MB, the oldest lines dropped first (usually a few weeks), and the most recent 2000 lines are also kept in memory for the Bot's developers.
- **Incidents:** for each server, the Bot keeps in memory its last 50 failures (a command, button or background task that failed): a short reference, what failed, when, and a short reason such as "Discord refused: a permission is missing". No member, no message, no error text. The server's administrators see them on the dashboard, so they can match the reference a member was given. They are lost when the Bot restarts.
- **Monitoring:** when the Operator enables it, a metrics endpoint publishes counters to the Operator's monitoring system. These include the display names of the most active members, but no Discord IDs.
- **Error reports:** when the Operator enables it, the details of an unexpected error are sent to an error-tracking service chosen by the Operator (Sentry, or a GlitchTip server the Operator may host). A report contains the error, the code where it happened, the server's ID, the command or button involved, and the Bot's warning and error log lines from just before it. Those lines can include usernames, Discord IDs or what was typed in a command. A report does not include the data the code was working on, dashboard sessions or credentials. Reports are kept according to that service's retention settings.
- **Backups:** the database and the configuration file are copied every day to the Operator's server, readable only by the Bot's account there, and may be copied off-site, encrypted. Only the last few copies are kept (7 by default, a week for the off-site copy), and older ones are deleted. Dashboard sessions are never included.

## 7. How long data is kept

- Member directory: as long as you are a member of the server; your entry is deleted when you leave it (at the Bot's next start if it was offline then).
- Your other data on a server: 30 days after you leave it, unless you come back within that time, what is yours alone (XP, birthday, reminders…) is deleted and what you share with others is anonymised, as `/mes-donnees supprimer` does (section 9).
- XP gain log: 400 days, then summed per month (see section 3).
- Dashboard sessions: 24 hours.
- Dashboard audit log: one year.
- Earlier module settings kept by the dashboard: 90 days.
- Reports of a message to the moderators: one year after the message was first reported.
- Who wished a newcomer welcome: 9 days after the welcome message (the button closes after 7).
- The date of each "feur" answer: 8 days.
- Badges: as long as you are on the server; a badge isn't taken back when the data it was worked out from goes (an emptied playlist, for instance).
- AI usage counters: about two days.
- One-time reminders: deleted when they are sent.
- Secret Santa wish lists and gift marks: 30 days after the exchange date (90 days after the session was created when it has no date), or sooner when the session is cancelled or replaced.
- Technical logs: a few weeks (see section 6).
- Backups: about a week by default (see section 6).
- Everything stored for a server: deleted, with that server's settings, 30 days after the Bot leaves the server (kicked, or the server deleted), unless it is added back within that time.
- Everything else: as long as the feature is used in the server, or until it is deleted by you, by the server's administrators or by the Operator on request.

## 8. Why the data is processed

The data is processed to provide the features that you, or the administrators of a server you are in, chose to use. That covers the Operator's and the server administrators' legitimate interest in running the server and its tools, and the requests you make yourself, such as a reminder or a birthday. Moderation records are kept to keep servers safe. Logs and backups are kept to run the Bot reliably and to recover from failures.

## 9. Your rights

You can do two of these yourself, on every server at once, with the commands below or from your space in the dashboard ("Mes données"), which do the same:

- `/mes-donnees exporter` sends you a file, visible to you alone, with what the Bot's features store about you.
- `/mes-donnees supprimer` deletes what is yours alone (XP and its log, birthday, reminders, ZUnivers and vote reminders, "feur" counters and their dates, badges, AI usage counters, Secret Santa wish lists and gift marks, giveaway entries, who wished you welcome and the welcomes you gave, member directory entry…) and anonymises what you share with others: your votes still count, but no longer under your name, and the polls, suggestions, playlist tracks, AI questions, giveaways, starboard posts, role menus, book club drafts and season podiums you are in no longer name you, nor do the giveaways you started, the suggestions you decided on and the songs you proposed. It keeps moderation records: the sanctions you received or gave, and the reports of your messages or that you handled (if you reported a message, the report no longer names you, but your reason stays). It also keeps the Secret Santa draws already made, a Secret Santa you organise until its draw, and your Tricount groups while you still owe or are owed money there; once you are settled up, they no longer name you and your recurring expenses stop. The dashboard's own records (section 4: your session, the audit log and the administrators' earlier settings) are neither in the file nor deleted by the command: they go at the end of the time stated there. Configuration written by a server's administrators (a first name, a linked Spotify account) is handled by that server's administrators.

You can also ask the Operator, at the address in section 1, to:

- access the data the Bot holds about you;
- correct it;
- delete it;
- object to or restrict its processing.

The Operator will answer within a reasonable time, and at the latest within one month. Some data may have to be kept where that is needed to keep a server safe, such as moderation records. You can also:

- stop using a feature, or ask a server's administrators to disable it;
- leave a server, which removes you from its member directory;
- lodge a complaint with your data protection authority (in France, the CNIL).

## 10. Children

The Bot is meant to be used on Discord, which requires its users to meet a minimum age (13, and older in some countries). The Bot is not intended for children below that age. If you believe a child has provided personal data through the Bot, contact the Operator and it will be deleted.

## 11. Security

Configuring a server in the dashboard is limited to its administrators, and a member's space to that member's own data on the servers they belong to; both are re-checked against Discord at least every minute. Sessions are stored as hashes, and secrets are never shown in the dashboard. The database and backups are kept on servers controlled by the Operator. No system is perfectly secure: if you notice a problem, please report it to the address in section 1.

## 12. Changes to this policy

This policy may change as the Bot evolves. The current version is always the one published in the Bot's repository, with its effective date at the top.
