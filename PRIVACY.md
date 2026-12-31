# Privacy policy

Last changed: December 30, 2026

This covers the mulligan-bot that Matthew Helfgott hosts on Discord. The code is free for anyone to
run. If someone else runs the copy you use, ask them what they do with your data.

## What is stored

- **Sets of hands:** the decklists, sideboarding, deck names, thread name and settings that were
  entered, and the hands that were dealt.
- **Votes:** what you voted on each hand and when, with your Discord user ID and the name you had on
  that server.
- **Who started a set or added hands:** their Discord user ID.
- **Where it was posted:** the IDs of the server, channel, thread and the bot's messages.
- **Card names** it has looked up, and whether each is a land. These are kept, but aren't linked to a
  person, set or server.

The bot doesn't store what people write in the channels. It also keeps technical logs of errors, which
can include some of the details above. Older logs are replaced over time.

## What it is used for

Only to run the bot: to post hands, count votes, show who voted what, and fix problems. Votes aren't
secret: anyone who can use the bot in the thread can see who voted what. Nothing is sold or used for
advertising.

## Where it goes

- **Discord:** the bot posts hands, names and results there. It may also send a direct message to the
  person who started a set if something goes wrong.
- **[Scryfall](https://scryfall.com):** the bot sends it card names, to find out which are lands. It
  sends nothing about you or your server.
- **Backups:** encrypted copies are kept with a cloud storage provider.

## How long it is kept

- A set and its votes are deleted 45 days after voting ends. The bot's messages stay on Discord, with
  the names in them. To remove those too, delete the set before then, or the messages by hand later.
- A setup that is never finished is deleted after about a day.
- Backups are made every night, and keep deleted data for up to about 60 days more.

## Having it deleted sooner

- **A set:** use `/mulligan delete` in its thread. The person who started the set can do that, and so
  can anyone with the Manage Threads permission. It deletes the votes and the bot's messages too.
- **A thread or channel:** deleting it on Discord also deletes the sets in it.
- **A whole server:** removing the bot from it deletes all of its sets.
- **Only your own votes, or anything else:** get in touch.

If the bot is offline when a thread, channel or server goes away, those sets are deleted after the 45
days instead.

## Contact

Open an [issue on GitHub](https://github.com/matthewhelfgott/mulligan-bot/issues). Issues are public, so
only say what you need, and leave out anything private.

If this policy changes, the new version will be on this page, with a new date.
