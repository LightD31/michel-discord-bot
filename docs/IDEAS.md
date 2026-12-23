# Michel·le: product ideas (round 9)

*22 December 2026. Ideas only, no code changed. Nothing here is planned or split into lots yet.*

Commands in **bold** don't exist yet; commands in `code` do. The French names are proposals.

1. [What I saw](#what-i-saw)
2. [The ten ideas at a glance](#the-ten-ideas-at-a-glance)
3. [The ideas](#the-ideas)
4. [What other bots do](#what-other-bots-do), with three new candidates
5. [First reserves](#first-reserves)
6. [Discarded](#discarded)
7. [How they feed each other](#how-they-feed-each-other)

**How this was produced.** I read the docs, the previous round and its backlog, and the member-facing code of about fifteen modules. I ran the dashboard demo as a developer, an admin and a member; member and admin pages also at phone width. The demo has invented members, and I had no usage figures from a real server. So "where it goes quiet" comes from what the code posts and when, not from watching people.

---

## What I saw

### A member's week with Michel·le

| When | What happens | What the member can do |
|---|---|---|
| Any message | XP, silently. 🇫🇪🇺🇷 if it ends in "quoi" | Nothing |
| 20:00, every day (Spotify on) | The playlist vote: keep this song or not | **One click. The only daily appointment** |
| Sunday, 18:00 | The Gazette | Read it. It has no button |
| Now and then | A level, a birthday, a star, a live, a badge | Mostly nothing |
| End of a season | The podium | Be on it, or not |
| December | Secret Santa | Play with someone else |

### What I take from it

- **Michel·le talks, members watch.** Almost everything goes from the bot to a member. Secret Santa is the only module where members really play *with each other*, and it lasts one month a year.
- **Monday to Saturday is quiet**, apart from 20:00. Nothing starts, builds up or ends during a week.
- **The daily vote runs dry.** It only draws songs never put to the vote (`pick_vote_track`). Once every song has had its evening, no poll opens unless someone adds a song. The best habit on the server has an end date. It is also only ever negative: the question is always "do we delete it?".
- **Recognition is individual, and finite.** Six one-time badges and a podium for the most talkative. Nothing the server achieves together, and nothing for someone who reads a lot and writes little.
- **The bot remembers, but never reminisces.** It has dates for songs, stars, votes, seasons and arrivals. It shows totals from them, never a story.
- **Two moments have no answer:** coming back after months away, and "who's up for a game tonight?".
- **Mon espace is a settings page.** It's clear and pleasant on a phone, but nothing in it changes from one day to the next except the agenda.

### Modules that feel unfinished

- **Feur**: the server's best-known joke has a counter and a switch. The joke itself never evolves.
- **La Gazette**: well made, but members can't put anything in it.
- **Agenda**: lists what's coming, and is no help in making something happen.
- **Suggestions**: an approved idea can stay "approuvée" for ever; nothing brings it back.
- **Succès**: six badges, one level each. After that, `/succes` has nothing new to say.

Small things noticed on the way, unrelated to the ideas: the Spotify page says « Suivi des écoutes Spotify », which the module doesn't do; `/feur-stats` drops the space before the colon in a member's own counts (« Total: »); the Gazette's day is typed as a number from 1 to 7.

---

## The ten ideas at a glance

| # | Idea | Kind | For | Effort |
|---|---|---|---|---|
| 1 | 🕵️ [Missions secrètes](#1--missions-secrètes) | New module | Regulars, lurkers | L |
| 2 | 🏆 [La Coupe de la playlist](#2--la-coupe-de-la-playlist) | Spotify + seasons + VLR bracket + Gazette | Voters | M |
| 3 | 📖 [Le Petit Michel](#3--le-petit-michel) | New module | Everyone, newcomers most | M |
| 4 | 🔥 [Qui est chaud ?](#4--qui-est-chaud-) | New module | Organisers, shy members | M |
| 5 | 🤝 [Le Greffe](#5--le-greffe) | New module | Regulars | M |
| 6 | 🎭 [Chiche !](#6--chiche-) | XP + AI persona + Gazette | The whole server | M |
| 7 | 📰 [Les petites annonces](#7--les-petites-annonces) | Small delight | Gazette readers | S |
| 8 | 🇫 [Michel·le tend la perche](#8--michelle-tend-la-perche) | Small delight | Everyone | S |
| 9 | 👋 [Te revoilà](#9--te-revoilà) | Small delight | A returning member | S |
| 10 | 🎪 [La Soirée](#10--la-soirée-the-ambitious-bet) | Ambitious bet | Organisers | XL |

S: a day or less. M: a few days. L: one to two weeks. XL: several lots.

---

## The ideas

### 1. 🕵️ Missions secrètes

**Pitch.** Each week, whoever wants one gets a secret word to slip into a normal conversation without being caught, while everyone else tries to spot them. It lays a quiet game over the chat people already have. For regulars, and for lurkers, who make the best detectives.

![Missions secrètes](ideas/mock-missions.jpg)

**A scene.** On Monday, Rose clicks **🕵️ Ma mission**:

> Ton mot : **raclette**. Une phrase d'au moins 6 mots, dans un salon que tout le monde voit. Je te surveille. Les autres aussi.

On Wednesday she writes « Franchement ce boss c'est comme une raclette en juillet ». Hugo finds that odd, clicks **🚨 Griller quelqu'un**, picks Rose and types "raclette":

> ✅ Bien vu, Hugo. Rose devait placer « raclette » : l'agent est grillé.

A wrong guess costs one of his three accusations: « ❌ Raté. Rose parle toujours comme ça. Il t'en reste 2. » On Sunday, the Gazette unmasks everyone.

**Why after a month.** The words and the players change, and people learn each other's tells. Even in a week without a mission, you read a strange sentence differently.

**Smallest version.** One card a week, one kind of mission (place a word), a list of about 200 words, accusations by name and word, results on the card and in the Gazette. **Then:** words taken from Le Petit Michel. **Later:** two-agent missions (make someone *else* say it), a yearly "agent of the year".

**Reuses.** The message listener and `MESSAGE_CONTENT` intent, `bot_messages`, the Gazette. No AI. **Effort: L**, mostly the fairness rules and their tests.

**New data.** Per round: member, word, when it was placed, the link to the message, accusations. Never the message's text. Personal; deleted a week after the round. *Privacy cost: low, but new in kind:* Michel·le compares players' messages with their word, so the "Ma mission" reply must say so.

**How it could fail.**
- *Spam to place the word:* six words minimum, and only the first placement counts.
- *Accusing at random:* three accusations, and both the name and the word must be right.
- *Unwanted pings:* none. No DM either; you look at your mission when you want.
- *A quiet server:* under 4 players on Tuesday evening, the round closes: « Pas assez d'agents cette semaine. Je garde les mots au chaud. » After two such weeks, rounds stop until someone clicks **Relancer**.

---

### 2. 🏆 La Coupe de la playlist

**Pitch.** Once a season, the 16 best-loved songs of the playlist meet in duels, one each evening at 20:00, until one is the song of the season. It gives the daily vote a second life and a happier question: which one do you love most?

![La Coupe de la playlist](ideas/mock-coupe.jpg)

**A scene.** At 20:00, in the usual place of the vote:

> 🏆 **Laquelle tu gardes sur une île déserte ?**
> 🅰️ Voyage voyage · 🅱️ Around the World

Léa listens to both extracts, votes, and complains in the channel. Two weeks later:

> « Around the World » est la chanson de l'hiver. 9 à 7 en finale. Ajoutée par Inès un mardi de mars, sans un mot. Bien joué, Inès.

**Why after a month.** The 20:00 habit already exists. A cup lasts 15 evenings, then makes way for the normal vote until the next season: rare enough to be awaited, and each evening has a before and an after.

**Smallest version.** 16 songs among those a vote kept, best keep scores first, two per member at most. One duel an evening *instead of* the daily vote, a bracket image, a winner's card, the list of past winners. **Later:** themed cups (the '90s, « les plus détestées »), predicting the bracket, a "guess who added it" evening.

**Reuses.** The daily vote's schedule, buttons and retries; the extracts; the vote archive for the seeding; the VLR.gg bracket renderer, which already fits 8 matches per round, exactly 16 songs. **Effort: M.** The renderer has to be lifted out of the VLR feature, and the daily vote must learn to step aside.

**New data.** One document per cup, with the votes by member. Personal in the same way as today's votes: anonymised on deletion, kept as history. *Privacy cost: low.*

**How it could fail.**
- *Friends voting for friends:* the card doesn't say who added the songs until the duel closes, and nobody can vote in a duel that includes a song they added.
- *Too few votes:* no extension, or the calendar slips. The higher seed goes through: « Personne n'a voté. Je tranche : Desireless passe. »
- *A song's fan feels hurt:* losing a duel never removes a song.
- *More noise:* none, it replaces a post.
- *A small playlist:* fewer than 16 kept songs make a cup of 8.

---

### 3. 📖 Le Petit Michel

**Pitch.** The server's own dictionary: its running jokes, nicknames for things and legendary failures, written by members and voted in. Newcomers finally understand what everyone is laughing at, and Michel·le starts using the words.

![Le Petit Michel](ideas/mock-petit-michel.jpg)

**A scene.** Léa right-clicks a message, **📖 Au dictionnaire**, and writes a definition in a form:

> **faire une Lacanau** — loc. verbale
> Annoncer « j'arrive dans 5 minutes » alors qu'on est encore sous la douche.
> 2 voix sur 3 pour entrer au dictionnaire

Three members adopt it. Three weeks later, Tom, who has just arrived, types **/definir** and gets the joke. Someone asks Michel·le whether Hugo is coming: « À ce stade, c'est une Lacanau. »

**Why after a month.** It gets better with age, unlike most features. Each entry is a small honour for its author, it is useful to every newcomer, and hearing the bot use *your* word is a reward no badge gives.

**Smallest version.** The right-click form, a card with three votes to adopt, **/definir** with autocompletion, a "word of the week" in the Gazette. **Later:** the AI knows the entries, a "Que veut dire… ?" link in the welcome message, a dictionary page in Mon espace, and once a year « Les nouveaux mots du Petit Michel ».

**Reuses.** Forms, vote buttons, the suggestion flow as a model, the AI prompt's server context. Right-click entries have room: the bot uses 4 message ones, and [Discord now allows 15 per type](https://docs.discord.com/developers/change-log). **Effort: M.** The AI part adds an S.

**New data.** Word, definition, author, voters, a link to the message. Shared: the author is anonymised on deletion, the entry stays. *Privacy cost: medium*, because a definition is about people. The source message is linked, never copied. If the AI part is on, the few entries matching the question go to the provider: a new line in `Privacy.md`.

**How it could fail.**
- *Mocking someone:* **🙈 Ça me vise** takes the entry down at once, without a vote and without saying who clicked; staff alone can put it back.
- *Someone abuses that button:* staff see in the mod log who used it.
- *Floods:* two proposals per member per week; one without three votes in 7 days quietly goes.
- *An empty dictionary:* it is only announced once 5 words are in. Below that, it is just a form and a command.
- *AI cost:* no extra call, a few hundred characters more in a question already being asked.

---

### 4. 🔥 Qui est chaud ?

**Pitch.** Say you're up for something tonight without anyone knowing it's you. Michel·le reveals the names only when there are enough people, so nobody is ever left alone with an unanswered "someone for a game?".

**A scene.** At 20:15, Nino types **/chaud** `Mario Kart`, 4 people, until 22:00. The channel sees:

> 🔥 Quelqu'un est chaud pour **Mario Kart** ce soir.
> Encore 3 personnes et je balance les noms.
> [🔥 Moi aussi]  [Me retirer]

Two clicks later, « Encore 1 personne. » Then:

> 🔥 **C'est parti pour Mario Kart !** Nino, Rose, Tom et Inès sont chauds. Rendez-vous dans 🔊 Salon jeux.

If 22:00 comes first, the message disappears, and nobody in the channel learns it was Nino.

**Why after a month.** It removes a real social cost, and the need comes back every week. It is as useful with 8 members as with 80.

**Smallest version.** One command, one card, a threshold from 2 to 10, an end time today. At the threshold, one ping to those who clicked. **Later:** recent activities suggested as you type, a follow-up into [La Soirée](#10--la-soirée-the-ambitious-bet), a hint on the best hour from the activity heatmap (« Le jeudi à 21 h, il y a du monde. »).

**Reuses.** Giveaway-style entry buttons and scheduled closing, the date reading of `/rappel creer`. **Effort: M.**

**New data.** Activity, threshold, end time, who clicked. Personal; deleted the day after. *Privacy cost: low.*

**How it could fail.**
- *Pings:* only people who clicked are pinged, once. No role ping, or people would mute it.
- *Anonymous nonsense:* the activity is short, names appear in the end, and staff can see the author in the mod log at any time. The command says so.
- *Several half-full cards:* one open card per member, three per server.
- *Nobody clicks:* the card leaves no trace. That is the point.

---

### 5. 🤝 Le Greffe

**Pitch.** « Je te parie que… » finally has consequences. Michel·le writes the bet down, both sides sign, and months later the bot comes back to collect.

**A scene.** Tom types **/pari**: "Hugo ne finira jamais Elden Ring", 1 June, the loser sings in voice chat.

> 🤝 **Tom parie que Hugo ne finira jamais Elden Ring.**
> Échéance : 1er juin 2027 · Gage : chanter en vocal
> Hugo, tu signes ?
> [✍️ Je signe]  [Je me défile]

On 1 June:

> ⏰ L'heure est venue. **Hugo, Elden Ring : fini ou pas ?**
> Il y a cinq mois, ça parlait beaucoup.
> [Tom a gagné]  [Hugo a gagné]  [Match nul]

**Why after a month.** It *starts* working after a month: every bet is a small bomb placed in the future. The unpaid forfeits (« 2 gages en attente. Je n'oublie pas. ») are a running joke that maintains itself.

**Smallest version.** Two people, a date, a forfeit, a settlement both must confirm, and **/paris** for the list. **Later:** bets others can join, the channel as jury when the two disagree, forfeits confirmed by the winner, due dates in the agenda, VLR.gg match predictions.

**Reuses.** The reminders' dates and due-check, forms, the agenda, the Gazette. **Effort: M.**

**New data.** The claim and the forfeit as typed, the two members, the outcome. Shared: a member who leaves or deletes their data voids open bets and is anonymised in settled ones. *Privacy cost: medium*: free text about a named person, kept for months.

**How it could fail.**
- *Betting about someone who doesn't want it:* nothing is recorded or kept until the other person signs.
- *Money:* the form says « Pas d'argent ici : un gage, un service, l'honneur. » and there is no amount or running total. It isn't policed beyond that.
- *Nasty forfeits:* refusing is one click, the card can be reported with `🚩 Signaler`.
- *Pings:* two people, on the day they chose.
- *Sore losers:* the two disagree, the bet is void in v1: « Match nul, faute de preuves. »

---

### 6. 🎭 Chiche !

**Pitch.** Each month Michel·le dares the whole server to reach a goal together, and pays the forfeit if it succeeds. A collective goal where the prize is making the bot ridiculous.

**A scene.** On the 1st:

> 🎭 **Chiche que le serveur ne fait pas 60 h de vocal en janvier.**
> Si je perds, je parle en alexandrins tout un week-end.
> ▓▓▓▓▓▓░░░░ 37 h sur 60 · 14 personnes ont aidé

On the 24th the bar is full: « D'accord, j'ai perdu. Je regrette déjà. » From Friday 18:00 to Sunday, every @mention gets its answer in alexandrines (where the AI's mention replies are on).

**Why after a month.** The goal changes (voice hours, new songs, stars, votes, people greeted), and members vote for the next forfeit, so losing Michel·le's dignity is always slightly different. Unlike the leaderboard, a lurker's one vote counts.

**Smallest version.** One monthly goal over two measures (voice hours, songs added), set about 15 % above the average of the last three months, and three forfeits. One needs no AI: for a weekend, "quoi" gets « COUBEH ». **Later:** forfeits proposed by members, goals tied to the season.

**Reuses.** `xp_events` (one row per 3 minutes of voice), playlist dates, the AI persona, the feur listener, the Gazette. **Effort: M.** The forfeit must be applied when the persona is read; it must not rewrite the admins' setting.

**New data.** One document per month: goal, progress, forfeit. No member. The number of helpers is recounted from existing data. *Privacy cost: none.*

**How it could fail.**
- *Farming:* voice already counts only with two people or more outside the AFK channel, and a goal also needs a minimum number of different helpers. Raw message counts are deliberately not a goal.
- *Goals out of reach:* set from the server's own past; a missed one lowers the next. « J'ai gagné. Personne n'en parle. On recommence. »
- *AI cost:* none of its own. The persona changes, not the number of answers.
- *A forfeit that annoys:* a weekend at most, and never applied to moderation, reminders or serious messages.

---

### 7. 📰 Les petites annonces

**Pitch.** A button under the Gazette lets anyone place a one-line classified ad in next Sunday's paper. The Gazette stops being a report and becomes something the server writes.

**A scene.** Sunday evening, Rose finishes reading and clicks **✍️ Passer une annonce**. A form asks for 140 characters. « ✅ C'est noté. Ton annonce paraît dimanche. » The next Sunday:

> 📌 **Petites annonces**
> *Échange* 3 h de ménage contre un carry en ranked. — Rose
> *Perdu* ma dignité, mardi soir, en vocal. Récompense. — Tom
> *Cherche* quatrième pour Lacanau. Sait conduire. — Inès

**Why after a month.** Waiting for Sunday to see your joke printed is a reason to open the paper, and reading the others' is a reason to write one.

**Smallest version.** That. **Later:** a guest editor each month who writes the opening lines, anonymous replies relayed as Secret Santa does.

**Reuses.** The Gazette, forms, the dashboard preview. **Effort: S.**

**New data.** The ad and its author, deleted a week after publication; Discord keeps the post. *Privacy cost: low.*

**How it could fail.** One ad per member per week, six per edition, always signed, no pings, no links. Admins see and can remove them in the preview before Sunday. No ads: no section, only the button.

---

### 8. 🇫 Michel·le tend la perche

**Pitch.** After years of answering "feur", Michel·le walks into the trap. Once in a while the bot ends a sentence with "quoi", and the first person to answer "feur" wins.

**A scene.** Thursday, 21:37, in the middle of a conversation:

> **Michel·le** : J'avais un truc à dire mais je ne sais plus quoi
> **Rose** : feur
> **Michel·le** : … Quatre secondes. Bien joué, Rose.

If nobody bites within five minutes, the message becomes « J'avais un truc à dire. Tant pis pour toi. » On Sunday: « 🇫 **A eu Michel·le** : Rose, en 4 secondes. »

**Why after a month.** It's rare and unannounced, and everybody has been waiting for this revenge. The surprise is the feature.

**Smallest version.** That, with ten sentences and a switch. **Later:** a hidden badge.

**Reuses.** The feur listener, dated feurs, the Gazette. **Effort: S.**

**New data.** The winner and the time taken, for the Gazette, 8 days like other feurs. *Privacy cost: none worth naming.*

**How it could fail.** *Interrupting:* once a week at most, in channels the admins listed, only where at least three people are talking. *Bad timing:* never within an hour of a moderation action in that channel. *Predictability:* a random day, not every week.

---

### 9. 👋 Te revoilà

**Pitch.** When someone speaks again after two months away, Michel·le says hello and offers what they missed. Coming back is awkward; this makes it easy.

**A scene.** Karim writes « salut, il se passe quoi ici ? » after five months:

> 👋 Te revoilà, Karim ! [📰 Ce que tu as raté]

He clicks, and he alone sees:

> **Depuis le 14 juillet**
> 👥 6 personnes sont arrivées, dont Nino et Tom.
> 🎵 47 chansons de plus dans la playlist.
> ⭐ Le message à lire absolument : celui de Rose, 11 étoiles.
> 🚀 Le salon photos existe : c'était une suggestion de Léa.
> 🎂 Ton anniversaire est passé. On te le souhaite quand même.

**Why after a month.** Each member meets it once or twice in their life on the server. It lasts because it is rare, and it catches people at the exact moment they decide whether to stay.

**Smallest version.** That. **Later:** a link to `/rattrapage`, new words from Le Petit Michel.

**Reuses.** Each member's last-activity time, already kept by XP; the Gazette's gathering, over a longer period. **Effort: S.**

**New data.** None. *Privacy cost: low*, but the hello says in public that someone was away, hence no duration in it.

**How it could fail.** One message per return, no ping, removed after an hour. Five a day per server at most, so a raid or an event doesn't fill a channel. Not for someone whose return is a sanction ending. Off by default, as some servers would rather not point it out.

---

### 10. 🎪 La Soirée (the ambitious bet)

**Pitch.** One card carries an evening from "we should do something" to the photos: the date, who's coming, who brings what, who owes whom. The organiser stops being the group's secretary.

**A scene.** Inès types **/soiree** `Raclette chez moi` and offers three dates.

> 🎪 **Raclette chez Inès**
> 📅 Sam. 16 janv. : 7 personnes · Ven. 22 : 5 · Sam. 23 : 4
> [Mes dispos]

She picks the 16th. The card changes:

> 📅 **Samedi 16 janvier, 19 h 30** · 7 personnes
> 🧀 Fromage : Tom · 🥔 Patates : Rose · 🍷 **Il manque : le vin**
> [Je viens] [Je m'en occupe] [Changer d'avis]

The day before, those coming get one DM: « Demain, 19 h 30, chez Inès. Tu apportes : les patates. » On Sunday the card asks who paid what; Tom enters 34 €, and the balances are already in Mon espace. The best-starred photo ends up in the Gazette, and a year later: « Il y a un an, la raclette chez Inès. Rose avait fait des patates pour quinze. »

**Why after a month.** It's a tool, not a game: every outing needs one. Other bots find the date, and at least one also splits expenses, but I found none that handles who brings what. Michel·le already has the poll, the calendar, the reminders and the accounts; they just don't know each other.

**Smallest version (L).** The card with dates and availability, then the chosen date as a Discord event (already picked up by the agenda), and one reminder. **Then:** the "who brings what" list, the Tricount group, the souvenir, evenings that repeat, whose turn it is to host.

**Reuses.** Polls, Discord events, `/agenda`, reminders, Tricount, the starboard, Mon espace. **Effort: XL** in all: five modules, a long-lived state, dashboard included.

**New data.** Participants, availability, what each brings. Personal; deleted 30 days after the evening, except the Tricount group, which follows its own rules. *Privacy cost: medium*: where people are on a given evening. The address is not a field; the form says to share it by message.

**How it could fail.**
- *Too heavy for a simple evening:* a title and one date are enough; everything else appears only if used.
- *Not used:* friends already have a group chat for this. That is the real risk, so ship the L version and look before building the rest.
- *Pings:* one the day before, one if the date changes, only to those coming.
- *Someone is left out:* the card is visible where it is posted, and never lists who hasn't answered.

---

## What other bots do

*Added 23 December.* Two questions: what are we missing, and is what we call new really new? I read the pages of about a dozen bots and saw others only in search results; those are marked †. All of it is what the bots promise, not whether people still use them after a month.

### What it changes in the ten ideas

| Idea | Who already does something close | What I change or keep |
|---|---|---|
| 1. Missions secrètes | mosus† (open source, up to 15 players, last updated in 2022): sneak a random word into your messages. UnderCover†: a hidden-word game with word packs per server | **Not a new mechanic, and I had said nothing about it.** What stays ours: it lasts a week inside normal chat, bystanders can accuse, and the Gazette reveals. Words from Le Petit Michel move up to the second step |
| 2. La Coupe | [Alto](https://discordbotlist.com/bots/alto): song contests, a hall of fame, and no voting for your own song | **Two borrowings.** You can't vote for a song you added (« C'est ta chanson. Ce soir, tu regardes. », seen by you alone), and past winners stay listed |
| 3. Le Petit Michel | Dictionary†: a custom dictionary per server, for inside jokes among other things | Nobody seems to have the vote, or the bot *using* the words. Those two are the idea; without them it's a glossary |
| 4. Qui est chaud ? | Ordinary group finders show names from the start. SwipeCord† reveals two people who like each other | I found no bot that hides names until a group is big enough. **The most original of the ten** |
| 5. Le Greffe | Bettor† and PerfectOddsBot†: bets with points | They all need a currency. A forfeit and a date months away still look like ours |
| 6. Chiche ! | [rigytoni](https://discordbotlist.com/bots/rigytoni): one pet for the whole server; big feeds need several people | **Borrowed:** a goal also needs a minimum number of different helpers, so two people in voice all month can't win it alone |
| 9. Te revoilà | [Catch Me Up](https://discordbotlist.com/bots/catch-me-up): AI summaries of unread messages | `/rattrapage` already covers that. The hello at the right moment is the part nobody has |
| 10. La Soirée | [Assemble](https://discordbotlist.com/bots/assemble) and [Slotify](https://discordbotlist.com/bots/slotify): find the date. PartyGoblin†: events, polls and shared expenses | **I had written that no bot joins these up; at least one claims to.** "Who brings what" I found nowhere. From [Movie Night](https://discordbotlist.com/bots/movie-night), a later step: remember whose turn it is to host |

I found nothing close to ideas 7 and 8, which only make sense with a Gazette and a feur.

### Three new candidates

They are challengers, not additions: ten ideas are already too many to build. Each says what it would replace.

#### A. 🔎 Qui a dit ça ?

**Seen elsewhere.** [Channelguessr](https://www.lesswrong.com/posts/ffbTgGCMrz7goMa5L/channelguessr-a-discord-game) picks an old message from the server and asks who wrote it, where and when. **Our version** draws only from the starboard: messages people already chose to celebrate, never a random sentence someone would rather forget.

**A scene.** Wednesday, 19:00, the emptiest evening of the week:

> 🔎 **Qui a dit ça ?**
> « Je ne suis pas en retard, je prends de l'élan. »
> 11 étoiles, un soir de mai.
> [Rose]  [Tom]  [Hugo]  [Inès]

The next day:

> C'était **Tom**. 3 bonnes réponses sur 8. Quatre personnes ont dit Hugo, qui aimerait savoir pourquoi. [Revoir le message]

**Why after a month.** It uses up one message a week and people keep adding new ones. The link at the end sends everyone back to the old conversation, which is half the pleasure.

**Smallest version.** One message a week, at least a month old, four names, results the next day. **Later:** "which year?", and a special edition on the server's birthday.

**Reuses.** The starboard already keeps each message's link, author, date and stars. Vote buttons, a scheduled card. **Effort: M** (small end). **New data:** who answered what, deleted after a week. The text is read from Discord when needed, never stored. *Privacy cost: low.*

**How it could fail.**
- *Embarrassing its author:* a **🙈 Pas celui-là** button for them alone withdraws the message for good. Only authors still on the server are drawn.
- *A private channel:* only messages from channels everyone can see.
- *Cheating:* Discord's search finds it in ten seconds. « Chercher, c'est tricher. Je ne verrai rien, mais toi, tu sauras. »
- *A small starboard:* it needs about 20 messages, or it doesn't start.

**It would replace** Te revoilà, if you want a weekly meeting rather than a rare surprise. It also takes the place of « Il y a un an » in the reserves: same nostalgia, with something to do.

#### B. 🔥 La série

**Seen elsewhere.** The Wordle app on Discord† posts the group's results each day and counts a streak for the *group*. It isn't yours to lose, it's everyone's to keep. **Our version** is one line on the evening vote:

> 🔥 **23 soirs d'affilée** à 3 votes ou plus. Le record est à 41.

An evening short of votes: « La série s'arrête à 23. On repart de zéro, sans rancune. »

**Why after a month.** By then the number is worth protecting, and the third voter of the evening is a small hero. **Smallest version:** that line. **Reuses:** the vote is already extended when it has fewer than 3 votes, so the rule exists. **Effort: S. New data:** two numbers per server, no member. *Privacy cost: none.*

**How it could fail.** *Guilt:* never a ping about it, never who was missing. *A running-dry playlist:* evenings without a vote don't count either way, and the Coupe's evenings do. *A quiet server:* the line only appears from 3 evenings on.

**It would replace** nothing. It is an afternoon's work on a card that already exists, and it's a good first step towards the Coupe.

#### C. 🖼️ L'album (a second ambitious bet)

**Seen elsewhere.** Collecting is what the biggest game bots share: Pokétwo, Mudae, Karuta. [Glimbo](https://discordbotlist.com/bots/glimbo) makes AI cards out of a server's own members and jokes. **Our version** is a football-sticker album: thirty stickers drawn from the server's real life, no AI, no shop, and an end.

**A scene.** Monday, Rose opens her weekly packet, the only one she gets:

> 📦 **Ta pochette de la semaine**
> N° 7 · Hugo, « légende du vocal »
> N° 19 · « Voyage voyage », gardée 6 voix contre 1
> N° 23 · Lacanau (loc. verbale). **En double !**

She types **/echange**. Tom has number 12, she has two 23s. « Marché conclu. Il te manque la 4, la 9 et la 28. Inès a la 9 en trois exemplaires. »

**Why after a month.** Alone, twelve packets of three give you about 21 of the 30 stickers. The rest are in other people's hands, so you have to *talk to them*. When the album closes, everyone keeps a picture of that season.

**Smallest version (L).** Twelve weeks, 30 stickers from members who agreed, kept songs and starred messages, one packet a week, swaps between two people, the album in Mon espace. **Then:** words from Le Petit Michel, a printed-page image at the end, a golden sticker for the Coupe's winner. **Effort: XL** in all.

**New data.** Who owns which stickers, who agreed to be one. Personal; stickers of a member who leaves become « Joueur transféré ». *Privacy cost: medium*: members' faces are used, so each one says yes first.

**How it could fail.**
- *It turns into a slot machine:* everyone gets the same packet, once a week. Nothing earns more: no messages, no money, no streak. No rare stickers either.
- *Too few swappers:* it needs about eight people. Below that, it isn't offered.
- *Trades that feel unfair:* one for one only, and both confirm.
- *Work each season:* the bot proposes the thirty, an admin removes what they like.

**It would replace** La Soirée as the ambitious bet if your members don't meet in real life.

### What they have and Michel·le doesn't

| Feature | Found in | My opinion |
|---|---|---|
| Voice channels created on demand | [TempVoice](https://discordbotlist.com/bots/tempvoice), [Astro](https://discordbotlist.com/bots/astro-6712) | **The one real gap.** Useful, not original. Worth an M if your voice channels fill up; otherwise skip |
| Film nights: shared list, vote, ratings | [Movie Night](https://discordbotlist.com/bots/movie-night), [WatchList](https://discordbotlist.com/bots/watchlist) | They do it very well. If you want one, invite one |
| "Which game do we all own?" | [Let's Play Something](https://discordbotlist.com/bots/lets-play-something) | Everyone must link a Steam account. Perhaps a later step of Qui est chaud ? |
| Year in review | [Server Wrapped](https://discordbotlist.com/bots/server-wrapped), and [Discord's own Checkpoint](https://discord.com/blog/checkpoint-2025-discord-year-in-review) | Confirms the discard: even Discord does it now |
| A pet raised by the server | [rigytoni](https://discordbotlist.com/bots/rigytoni) | I had discarded it as "cute for three days". That one is well rated, so I was too quick. Still not ours: Chiche ! takes its best rule |
| Money, shop, casino | Many | No. XP is enough, and gambling mechanics are the part of these bots I would not copy |
| Anonymous confessions | [Bunky](https://discordbotlist.com/bots/bunky) and others | No. Someone has to moderate them, and it goes wrong in small groups |
| Support tickets | Most all-in-one bots | Made for big public servers. `🚩 Signaler` covers the need here |
| Counting channel, daily quiz | Many | Nothing of this server in it |

**The overall picture.** Most of these bots give a server something to *consume*: cards, points, quizzes, the same everywhere. Very few use what a server has lived through, and those that do (Channelguessr, Glimbo) are the interesting ones. Michel·le already holds that memory. That is where to look for ideas nobody else can offer.

---

## First reserves

Good ideas that lost to a neighbour. I'd bring them back before inventing new ones.

- **📸 La photo de classe.** Each season, click within 24 hours to be on the picture: avatars in rows, Michel·le as the teacher, « Absents : Hugo, encore ». Charming and small (S–M). It lost to three other small delights, and is the best one for a server's anniversary.
- **🥸 L'infiltré.** A question, everyone answers in a form, the AI slips in a fake answer, and the server votes for the one that isn't human. Excellent on a game night. Too close to Missions secrètes to do both at once.
- **✍️ Cadavre exquis.** Each member adds a sentence seeing only the end of the previous one; the whole is revealed in the Gazette. Lovely for the Confrérie. Chains stall as soon as one person forgets.
- **🍵 Pause tisane.** For a tired moderator: slow mode for 10 minutes with a light message, lifted on its own. The one idea here for moderators. Useful, not memorable; fine as a filler in another lot.
- **🕰️ Il y a un an.** A Gazette section on the same week last year. S, but it needs a year of data to be good.

## Discarded

| Idea | Why not |
|---|---|
| Year in review per member | Everyone does it in December, and it is a leaderboard in disguise |
| Question of the day | Generic; ignored by the second week |
| Daily quiz or word puzzle | Better elsewhere, nothing of this server in it |
| Virtual currency and shop | Generic, and XP already plays that part |
| A Michel·le to feed and look after | Cute for three days, I thought; [one bot does it well](#what-they-have-and-michelle-doesnt). Still generic |
| Badge tiers (bronze, silver, gold) | More of the same, not a new reason to come |
| Weekly photo challenge | Works on servers that already do it; no need for a bot |
| Cemetery of deleted songs | A good joke, once. Better as a line in the Coupe |
| Musical soulmates, from the votes | Would reveal how people voted |
| "Guess who added this song" | Fun, but a mode of the Coupe rather than a module |
| Time capsule opened in a year | Nothing happens for a year; Le Greffe does it better |
| Server anniversary book | One day a year for weeks of work; start with the class photo |
| Guest editor of the Gazette | Kept as the next step of the petites annonces |
| The AI as judge of disputes | Three models giving verdicts is tempting; it soon picks on one person |
| AI answers in the voice of a member | Funny until it isn't. Consent is unmanageable |
| La Gazette read aloud as a radio show | My unreasonable favourite. Voice audio, music rights, and a novelty that fades |
| Michel·le runs for election against members | The other unreasonable one. Needs a real event to hang on |
| Weather report of the server's activity | Nice sentence, no use. Its data helps Qui est chaud ? instead |
| Film club with ratings | Good sites exist, and their lists are already full |
| Lending library, "who can help with…" | Empty on a small server, unread on a big one |
| Sponsor for each newcomer | Puts a duty on people; Le Petit Michel helps newcomers without one |
| Monthly council on approved suggestions | Right problem, dull ritual. A reminder to staff would do |
| Trial week for a module, with a usage report | Useful to admins, but it needs usage counts per server first |
| Shareable server setups | One deployment, few servers: copying a module's settings already exists |
| Moderator duty rota | The teams are too small for shifts |
| Heated-conversation detection by AI | Reads everyone, all the time, to be wrong often |

## How they feed each other

- **The Gazette is the stage.** Missions, the Coupe, new words, forfeits and ads all end up there. Each gives Sunday a better paper, and Sunday gives each an ending.
- **Le Petit Michel is the raw material.** Its words can become missions, and the AI's vocabulary.
- **One ritual at a time.** Missions run Monday to Sunday, the Coupe evening by evening, Chiche ! over a month. All three on at once would be too much for a small server: I would launch them a season apart.
- **No new role pings anywhere.** The only pings go to people who clicked, about what they clicked.
