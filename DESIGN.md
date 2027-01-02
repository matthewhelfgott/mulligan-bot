# mulligan-bot: design

A Discord bot that takes a decklist and a matchup, deals opening hands, and posts them in a
thread with **Keep** and **Mulligan** buttons on each one. When voting ends it posts a summary.

## 1. Starting a set

Discord pop-up forms hold at most five fields, and one form can't open another. So setup is a form
in two pages, with a short private message in between, followed by a private panel. Only the person who
ran the command can see them.

**`/mulligan new`** opens page 1:

| Field | Notes |
|---|---|
| Your deck's name | e.g. `UW Momo` |
| Opposing deck's name | e.g. `GW Offense` |
| Hands at 7, at 6 and at 5 cards | Three boxes, filled in with 8, 0 and 0. Used for preboard, and again for postboard if there is sideboarding |

The message after it also has a menu, **Use a recent deck**, if there are any: see below.

The sizes are on the first page because people missed that they could choose them on the panel. The
message after it has **Add decklist**, **Back** and **Cancel**. A number that can't be used is replaced
by its usual one, and the message then says so and has **Fix page 1** instead. If there are no hands or
more than 30, all three boxes go back to the usual numbers. Sending page 1 again with
the same sizes only changes the names. With other sizes, they are used for both boards again.

**Page 2:**

| Field | Notes |
|---|---|
| Decklist | Pasted text. Include the sideboard if there is one |
| Sideboarding | Optional. Either ins and outs, or a full postboard list |

### Recent decks

The menu lists decks from the server's sets, so that a list doesn't have to be pasted for every matchup.
Each line has the deck's name, the matchup, who started that set if they voted in it, and the date.

- A deck is offered for 30 days after its last hands were dealt (`RECENT_DAYS` in `bot/recent.py`), and only to
  people who can see the channel its set is in. That is checked again when it is picked.
- Decks with the name from page 1 come first, then the ones used last, up to Discord's limit of 25 lines.
- The same cards are listed once, as they were used last. One different card makes another line.
- Picking a deck opens it in a form like page 2, to check and change it. Above it is the name from page 1, or
  the picked deck's name if it replaces a deck that was sent before. The thread then gets its default name
  again. Sideboarding starts empty, as it is for another matchup, and adding it gives the usual number of
  postboard hands. Only the cards are filled in, not notes from the old paste.
- Changes are for the new set only, and nothing is saved until the form is sent. Closing it leads back to the menu.
  Discord ignores picking the same line twice, so the bot replaces the menu each time a form opens.
- Nothing is stored for this: the decks are read from the saved sets. Deleting a set also takes its deck out of
  the menu, unless another set has the same cards.

### The panel

**The setup panel** shows everything after page 2. Each setting has a **Change** button beside it, so that it's
clear what a button changes. Preboard and postboard hands have separate buttons, since one form can't hold both.

- From top to bottom: the deck names, the hands, the sideboarding, the deck, then the names with the voting time.
  Without sideboarding, the postboard row says that those hands are optional and has **Add sideboarding**.
- With a mistake, the box turns red, and **Fix before posting** comes right under the deck names. Names that were
  filled in and things to check come last.
- The channel, the place in a forum and play / draw are menus below the box.

| Setting | Default |
|---|---|
| Channel | The channel the command was used in. Text channels and forums are offered |
| Where in a forum | The post the command was used in, or a new post |
| Thread name | `UW Momo v GW Offense - 2026-12-29` (Discord's limit is 100 characters). If that name is used in the channel or forum, it gets a number: `… - 2026-12-29 (2)` |
| Preboard hands | The sizes from page 1 |
| Postboard hands | None until there is sideboarding, then the same as preboard, or 8 if preboard has none |
| Sideboarding | None. Either ins and outs, or a full postboard list |
| Play / draw | Split evenly, in random order. Can be all play or all draw |
| Voting time | 3 days |

For hand sizes, the user enters how many at 7, at 6 and at 5 cards, and the panel shows the total and each size.

**Nothing is posted until the user confirms.** The panel ends with the buttons **Create thread** (or **Create post** or **Post hands**), **Back** and **Cancel**.
**Back** leads to the message with the recent decks. What was typed stays, and **Overview** there returns to the
panel.

### Checks before Create is allowed
- The list was read, and any skipped lines are shown.
- The deck follows the rules: at least 60 cards in the main deck and at most 15 in the sideboard, before
  and after sideboarding. Anything else is a block. More than 60 is a warning. A commander
  counts as part of the main deck here, and with one, only sideboarding that changes the size is a warning. 40-card Limited decks aren't supported.
- Sets that were posted before these rules were checked keep working, also for **Deal more hands**. Only
  sideboarding that can still be changed is checked.
- At most 250 cards in the main deck, which leaves room for Battle of Wits decks, and 200 lines in the
  paste, not counting blank ones. A postboard deck has the same limits.
- Outs are in the main deck, ins are in the sideboard (if one was given), with enough copies of each.
  The two counts don't have to match, but if they don't and the deck gets more than 60 cards, the
  warning says both. A full postboard list can't have more of a card than the main deck and
  sideboard together. Without a sideboard these can't be checked, and the panel says so.
- Any line of the ins and outs that isn't understood is a block. In a decklist it is a warning.
- A full postboard list with less than half as many cards as the main deck, or with all its cards under
  a Sideboard heading, is a block. It is most likely the sideboard, pasted in the wrong box.
- If the decklist can't be read, the sideboarding is kept but not checked until it can.
- At most 30 hands at a time, preboard and postboard together, and 60 in one set, to keep threads
  usable.
- The bot has the permissions it needs in that channel. If not, **Check again** looks once more after
  someone has fixed them.
- If the forum requires a tag on every post, one is chosen for a new post.

### Forums
Every forum post is a thread, and threads can't hold threads. Teams often have one post for each deck,
so parallel posts would be easy to miss. In a forum a second menu therefore offers a new post or an
existing one:
- Started inside a post, that post is chosen already.
- With the forum picked from the channel menu, a new post is chosen. The menu lists the posts used most
  lately, then archived ones, up to Discord's limit of 25 lines.
- One post can hold several sets. Each has its own votes, buttons and summary. If there are several,
  `/mulligan more` asks which one.
- Whoever may create posts in the forum may start a new one. Whoever may write in its posts may put a
  set in an existing one, and add hands.

### Sideboarding format
```
-1 Mockingbird
-1 Get Lost
+1 Practiced Offense
+1 Avatar's Wrath
```

Names can be shortened when it is clear which card is meant. Cards going out are matched with the
main deck and cards coming in with the sideboard, so `-1 Momo` means Momo, Friendly Flier if no other
main deck card has the word Momo. The panel lists every name it filled in. A name that fits several
cards or none is an error, and nothing is posted until it is fixed. If the decklist has no sideboard,
cards coming in need their full names.

The form shows both deck names in the box's help text, and the decklist below the box: spells and lands
in two columns, each in alphabetical order, then the sideboard in two columns. The columns are lined up
with spaces in a code block, so long names are cut to fit on a phone. Cards that the bot doesn't know
are with the spells. The box comes first, because Discord only puts the cursor in it if nothing is above
it, and a phone's keyboard would cover it further down. **Deal more hands** asks for sideboarding in the
same form.

## 2. What gets posted

1. Intro: matchup, who started it, when voting ends, and a reminder to put reasoning in
   `|| spoiler ||` tags.
2. The preboard list.
3. Each preboard hand, with its buttons.
4. The ins and outs and the full postboard list.
5. Each postboard hand, with its buttons.
6. A closing message with **Summary so far**, **Who voted what**, **Deal more hands** and **End
   voting now** buttons.

A hand looks like this:

> 🟨 **6-CARD · (Pre) Hand 04: vs. GW Offense · on the play**
>
> Floodfarm Verge ⌄\
> Gleaming Bastion ⌄\
> Gleaming Bastion ⌄\
> Hallowed Fountain ⌄\
> Springleaf Drum ⌄\
> Practiced Offense ⌄\
> Sage of the Skies ⌄
>
> Voted (2): Ann, Bob
>
> `[ Keep ]` `[ Mulligan ]` `[ Peek ]` `[ Show everyone ]`

- Lands first, then spells.
- **Tapping a name folds open the whole card below it**, only for that person. Discord does this
  itself, with its Collapsible component from December 2026, and only loads a picture once its card is
  opened. The pictures are Scryfall's, whole and by link. A card without one says so.
- Hands use Discord's newer message format, which that component needs. Hands posted before that are
  embeds. Discord can't turn one into the other, so they keep their look, and a set can have both.
- If Discord refuses a hand with cards that fold, the bot posts it with a plain list of names.
- **Every hand shows seven cards, whatever its size.** Under the London mulligan you always look at
  seven, then put one on the bottom for each mulligan taken. Players know this, so the bot doesn't
  explain it or remind them how many to bottom.
- **Hand size must be obvious.** Titles start with 🟩 **7-CARD**, 🟨 **6-CARD** or 🟥 **5-CARD**, and
  each hand has a matching green, yellow or red bar. The size is always written out
  too, so nobody has to rely on color. The intro has a one-line key.
- Hands of different sizes are shuffled together.
- A hand and its buttons are one message, so a 24-hand set is about 30 messages. Discord limits how
  fast a bot can post, so expect it to take up to a minute or so.

### Voting

- Pressing **Keep** or **Mulligan** saves your vote and adds your name under the hand: `Voted (2):
  Ann, Bob`. That is how you see which hands you have done. Discord can't mark a button for
  one person only. It says `Voted (0)` from the start, so that the first vote moves the page less.
- One vote each. Press the other button to change it. Only a change, or the same
  vote again, gets a private reply, so voting adds nothing to the thread while people talk there.
- **Keep** on a 6- or 5-card hand opens a pop-up that asks which cards go on the bottom: 1 at 6, 2 at 5.
  The vote only counts once that is submitted. Pressing **Keep** again shows the earlier choice, to
  change it, and changing to **Mulligan** drops it. Like the pop-up of **Peek**, it can't be submitted
  after a restart of the bot or after an hour. Then nothing is saved.
- **Peek**, on each hand, shows you privately who voted what on it, in a pop-up. A private reply would
  appear at the bottom of the thread, far from an early hand. Discord adds **Submit** and **Cancel** to
  every pop-up. Here both just close it, but Submit gives an error if the bot restarted in between or
  the pop-up was open for over an hour. Discord also adds a notice that the form will be submitted to the
  bot, so the text starts by saying that there is nothing to submit. The cards of the hand come next,
  since the pop-up can cover it.
- **Show everyone** puts those names on the hand itself, for the whole thread. It is for talking hands
  over, often hours after voting. While shown, new votes appear at once. **Hide votes** puts them
  away. Both work after voting ends too.
- Both show what each person bottoms, below their name: `⬇️ Gleaming Bastion · Practiced Offense`. Where
  the hand is shown, only the bottomed cards are named, not what is kept.
- A list of voters that is too long stops after a whole person and says how many more there are.
- Until someone asks, a hand only shows who has voted, not how. **Summary so far** gives the counts
  for every hand, and **Who voted what** the names, as private replies.
- When voting ends, the bot posts only the summary. Later presses get a private "Voting has ended".
- Nobody is ever pinged: the bot sends its messages silently and mentions nobody.
- If the bot is down, a press fails and has to be repeated. Saved votes are safe, and old buttons
  work again once it is back. If it was down when voting ended, it posts the summary on return.

Discord's own polls were dropped because each posts a result message when it closes, which can't be
turned off. Emoji reactions were dropped because people can pick both.

### More hands in the same thread

**Deal more hands**, or `/mulligan more` inside the thread, opens a short form: pre or post, and
how many at 7, at 6 and at 5 cards. It shows the counts to confirm, then posts to the same thread.

If postboard is chosen and the set has no sideboarding yet, an **Add sideboarding** button comes first,
because Discord can't open one form from another. Until postboard hands are posted, **Change
sideboarding** corrects it.

- Uses the lists already saved.
- Numbering continues: after (Post) Hand 16 comes (Post) Hand 17.
- A set has one end time. Adding hands restarts the voting time for every hand in the set, and the
  summary covers them all.
- It asks for the ins and outs until the first postboard hands are posted. After that the postboard
  list is settled.
- The closing message is posted again at the bottom, and the old one loses its buttons.
- If someone else adds hands while you are confirming, yours are refused and you can ask again.
- If voting had already ended, the set reopens and a new summary is posted at the end. The private
  message says so first.
- Cards that Scryfall does not know are pointed out before postboard hands are dealt for the first time.
- Anyone who may start a set in that channel may add hands.

### Deleting a set

**`/mulligan delete`** inside the thread deletes a set: its decklist, hands and votes, and the bot's
messages for it. What people wrote there stays.

- The person who started the set can do it, or anyone with Manage Threads. It asks first, because it
  can't be undone. If a post has several sets, it asks which one.
- The thread is deleted too if the bot made it, nobody has written in it and no other set is there.
  Discord only allows that with Manage Threads, which is optional: without it, the empty thread stays.
- The saved data goes at once, also from the database's files. If a backup is running just then, those
  are cleared within about an hour. The messages follow one at a time, also after a restart.
- It is refused while the bot is still posting, or while the thread is locked and the bot can't write.
- Deleting the thread, or its channel, deletes the saved data too. Removing the bot from a server
  deletes everything from that server.
- Sets are deleted by themselves 45 days after voting ends. Their messages stay, but the buttons no
  longer work. This also catches threads and servers that went away while the bot was offline.
- Backups keep deleted sets until the backups themselves are replaced: the newest 14 nightly copies,
  and up to 30 days off-site if that is turned on, plus any time in the cloud storage's trash.

### Help

**`/mulligan help`** privately lists the commands and the main buttons, and what each one does. Its
text is in `bot/help.py`.

## 3. Dealing hands

- Each hand is an independent shuffle of the full deck, seven cards off the top.
- Hands with no lands or all lands are dealt again. They are always mulligans, so there is nothing to
  discuss. Hands with a card that couldn't be looked up are kept, and so is every hand from a deck
  without both lands and spells. So is a hand with a spell that can be played as a land, such as Sink
  into Stupor: it may be a real decision. Those cards count as spells everywhere else.
- The random seed of each batch is stored, so it can be reproduced or checked,
  given the same card types.

## 4. Summary

Posted automatically when voting ends, with the buttons **Who voted what** and **Full details**.
**Summary so far** shows the table of votes at any time.

**Full details** privately shows anyone every hand with its cards, who mulliganed, and who kept, with what
they keep and what they bottom. People who made the same choice are grouped, most popular first, and
Keep votes without a choice come last:

> 🟥 **(Pre) Hand 03** · 5 cards · on the play
> Floodfarm Verge · Gleaming Bastion ×2 · Hallowed Fountain · Practiced Offense · Sage of the Skies ·
> Springleaf Drum
> **Mulligan (1):** Bob
> **Keep (5)**
> **Ann, Cam, Di**
> Floodfarm Verge · Gleaming Bastion · Hallowed Fountain · Sage of the Skies · Springleaf Drum
> ⬇️ Gleaming Bastion · Practiced Offense
> **Eli, Flo**
> Floodfarm Verge · Gleaming Bastion ×2 · Hallowed Fountain · Sage of the Skies
> ⬇️ Practiced Offense · Springleaf Drum

If that doesn't fit in one message, it has pages of three hands, with **Previous**, **Next** and a menu to
jump. **Who voted what** works the same way, with six hands per page.
- Short pages suit a phone, and with three hands the menu has a line for every page: Discord allows 25.
  The sizes are in `bot/paging.py`. With smaller pages, a line covers several.
- Each button carries the page it is on. So pressing twice skips nothing, hands added meanwhile aren't
  passed over, people don't affect each other, and the buttons work after a restart.
- Votes never move a hand to another page. A page that is too long for one message has parts, and a hand
  that goes on in the next part repeats its title. Postboard hands start on a new page.
- A list of over 2,000 characters of names stops after a whole name and says how many more there are.
- Pages show the votes as they are when opened. If the set is deleted, the next press says so.

Sample:

> **Results: UW Momo v GW Offense**
> 8 hands: 4 keep, 4 mulligan
>
> Closest votes: (Pre) 01: 3 keep, 4 mulligan
> Unanimous: (Pre) 04, (Pre) 05, (Pre) 06, (Pre) 07

> **Results: preboard**
> 8 hands: 4 keep, 4 mulligan
>
> | # | Size | Keep | Mull | Result |
> |---|---|---|---|---|
> | 01 | 7 | 3 | 4 | Mulligan |
> | 02 | 7 | 2 | 5 | Mulligan |
> | 03 | 5 | 5 | 1 | Keep |
> | 04 | 7 | 0 | 7 | Mulligan |
> | 05 | 7 | 7 | 0 | Keep |
> | 06 | 7 | 7 | 0 | Keep |
> | 07 | 7 | 0 | 7 | Mulligan |
> | 08 | 7 | 6 | 1 | Keep |

Discord messages don't render tables, so the real one is aligned text. It also includes:
- Separate preboard, postboard and combined totals
- Results by hand size, by play or draw, and by number of lands
- Links to the closest hands only. Links don't work inside aligned text, and 60 of them don't fit
- Ties reported as **Split**, and hands nobody voted on as **No votes**
- Last, each 6- and 5-card hand that someone kept, with what people bottomed and how many made each
  choice, most popular first and without names. It is left out if nobody chose any cards

> **(Pre) 03** · 5 cards
> Floodfarm Verge · Gleaming Bastion ×2 · Hallowed Fountain · Practiced Offense · Sage of the Skies ·
> Springleaf Drum
> ⬇️ Gleaming Bastion · Practiced Offense (3)
> ⬇️ Practiced Offense · Springleaf Drum (2)

The overall totals and closest votes come first, then preboard, postboard and the bottomed cards as
separate messages, to stay within Discord's size limits. The bottomed cards can take several.

## 5. Reading decklists

Exports from Arena, MTGGoldfish, Moxfield and Archidekt are test cases. Lists grouped by card type
also work, with or without headings and blank lines. With no Sideboard heading, the card counts decide
where the sideboard starts, and the user is told.

### Deck links

The bot doesn't read them, and that isn't planned: pasting works for every site. A link gets a reply
explaining how to export and paste.

## 6. Technical notes

- Python 3.11 and discord.py, split into `engine/` (pure logic: parsing, sideboarding,
  dealing, tallying), `bot/` (Discord) and `storage/` (SQLite).
- Bot permissions: View Channel, Send Messages, Create Public Threads, Send Messages in Threads,
  Embed Links, Read Message History. Manage Threads, to delete empty threads and work in locked ones,
  can be left out. No privileged intents.
- Arena prints some cards under its own names. Those are looked up one by one if the grouped request
  doesn't know them, and only an exact match counts, so typos are still pointed out.
- Card types (for lands first and lands in the summary) come from Scryfall, cached locally, looked up
  by front face: full `A // B` names are not found. A card is a land if its front face is. Unknown
  cards sort with the spells, and hands containing one are left out of the land breakdown.
- Links to the card pictures come with the same lookup, and are asked for again after 90 days. Cards
  known from before are asked about once more, and a lookup that fails takes away nothing known.
  After one, pictures wait two minutes, so that nobody waits for them while Scryfall is down.
- Every message is saved as planned before it is sent, with its ID after, so a restart part-way
  through resumes. Before resuming, the bot checks its own recent messages in the thread, in case one
  was sent but not recorded.
- Threads are set to stay open for 7 days, and voting time is at most 7 days. The clock starts once
  everything is posted, so a delay in posting never uses up voting time.
- Votes are saved before the reply is sent. Lists, names, user IDs and votes are kept until the set is
  deleted.
- The setup messages use Discord's newer layout (`LayoutView`), which allows a button beside a text. A message
  can change to it but never back to normal text or an embed, so progress and Cancelled use it there too. After
  going back to a version from before it, setups that are open have to be started again. All the text of such a
  message can have 4,000 characters.
- User text can't mention anyone or break formatting, and voters' and card names can't add
  links. Long names are cut to fit.
- Tables: `sets` (deck, matchup, lists, settings, thread, status, end time), `batches` (board, seed,
  who asked, when), `hands` (batch, board, number, size, play/draw, cards) and `votes` (hand, user,
  choice, bottomed cards, time; one per user and hand). `removals` has the IDs of deleted sets'
  messages until they are gone from Discord. `posts` has every message of a set, with its ID once it is
  sent, and `cards` what Scryfall said about each card, with the link to its picture.
- Starting a set: anyone who can create public threads in the chosen channel. The bot checks the
  user's own permission there, not just its own.
- Ending voting early: the person who started the set, or anyone with Manage Threads. It asks first.

### When things go wrong
- Lost permission or a locked thread while posting: pause, tell the starter, offer Resume. Paused
  sets are also tried again whenever the bot reconnects.
- No connection to Discord: keep trying, up to 10 minutes apart, for as long as it takes.
- Deleted thread: delete its sets.
- Deleted hand: its saved votes still count.
- **End voting now** or **Deal more hands** while still posting: refuse until it finishes.
- **Create thread** pressed twice: only one thread is made.
- Setup panels that are never finished are deleted after a day.

### Running on small machines

The bot is meant to be cheap enough for a Raspberry Pi 2, next to other programs. There it uses about
35 MB of memory, and posting 16 hands took 21 seconds and at most 10% of one processor core.

- No image work: Discord gets the card pictures from Scryfall itself.
- A vote is one small database write and one edit of the hand. Several votes at once share an edit.
  Totals are counted only when shown.
- Hands are posted one at a time from a single queue, with small database writes.
- Scryfall is asked only about cards not seen before, or not for 90 days, in one or two grouped requests. No bulk card
  download. Runs in the background so a slow reply never blocks the bot.
- One timer for the next voting deadline, instead of checking every few seconds.
- No extra member or message caching.

### Known limits
- Nobody can vote while the bot is offline.
- The cards in a posted hand don't change. Fixing a wrong decklist means a new set.

## 7. Decisions

- Anyone who can create a thread in the channel can start a set.
- More hands can be added to an existing thread.
- Votes aren't secret: anyone can see who voted what, by asking.
- Votes use buttons, not polls or reactions, and nobody is notified when voting ends.

Plans and ideas are in the [issues](https://github.com/matthewhelfgott/mulligan-bot/issues).
