# Privacy policy

Last changed: January 1, 2027

This policy covers one bot: the copy of mulligan-bot that Matthew Helfgott runs on Discord. The code is
public, and anyone can run their own copy. This policy doesn't cover those copies: ask whoever runs
them what they do with your data.

## What is stored

- **Sets of hands:** the decklists, sideboarding, deck names, thread name and settings that were
  entered, and the hands that were dealt.
- **Votes:** what you voted on each hand, which cards you chose to bottom, and when, with your Discord
  user ID and the name you had on that server.
- **Who started a set or added hands:** their Discord user ID.
- **Where it was posted:** the IDs of the server, channel, thread and the bot's messages.
- **Card names** it has looked up, including anything else typed as a card, whether each is a land,
  and a link to its picture. These stay after a set is deleted, but aren't linked to
  a person, set or server.

The bot doesn't store what people write in the channels. It also keeps technical logs of errors, which
can include some of the details above. Older logs are replaced over time.

## What it is used for

Only to run the bot: to post hands, count votes, show who voted what, and fix problems. Votes aren't
secret: anyone who can use the bot in the thread can see who voted what. Nothing is sold or used for
advertising.

## Where it goes

- **Discord:** the bot posts the decklist, sideboarding, hands, voters' names, results and who started
  the set there. It may also send a direct message to that person if something goes wrong.
- **Others on the server:** for 30 days after a decklist was last used, the bot offers it for new sets to
  people who can see the channel it was posted in, with its name and matchup, and the name of whoever started
  the set if they voted in it. A set made from it has its own copy.
- **[Scryfall](https://scryfall.com):** the bot sends it whatever was typed as a card name, to find
  out which are lands and to get links to their pictures. Discord loads those pictures from Scryfall.
  The bot sends it nothing about you or your server.
- **Backups:** encrypted copies are kept with a cloud storage provider.

## How long it is kept

- A set and its votes are deleted 45 days after voting ends. The bot's messages stay on Discord, with
  the names in them. To remove those too, delete the set before then, or the messages by hand later.
- A setup that is never finished is deleted after about a day.
- Backups are made every night, and keep deleted data for up to about 60 days more.

## Having it deleted sooner

- **A set:** use `/mulligan delete` in its thread. The person who started the set can do that, and so
  can anyone with the Manage Threads permission. It deletes the votes and the bot's messages too.
  The thread itself can stay, such as when people wrote in it, and its title may have the deck names.
  If the bot has lost its permissions there, its messages stay until it gets them back or someone
  deletes them by hand.
- **A thread or channel:** deleting it on Discord also deletes the sets in it.
- **A whole server:** removing the bot from it deletes all of its sets, but not the bot's messages.
  Delete the sets first if you want those gone too.
- **Only your own votes, or anything else:** send an email to the address below. Your name can stay
  in messages that the bot already posted. Ask a moderator of the server to delete those.

If the bot is offline when a thread, channel or server goes away, those sets are deleted after the 45
days instead.

## Contact

For privacy questions, or to see, correct or delete your data, email <mulliganbot.discord@gmail.com>.
Include your Discord user ID and the server's name or ID, so that the data can be found.
You may be asked to show that the account is yours. If you email, your address and message are only used
to handle your request.

For anything else, you can also open an [issue on GitHub](https://github.com/matthewhelfgott/mulligan-bot/issues),
which is public.

If this policy changes, the new version will be on this page, with a new date.
