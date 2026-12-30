# Contributing

Bug reports, ideas and code are welcome. For anything bigger than a small fix, please open an
[issue](https://github.com/matthewhelfgott/mulligan-bot/issues) first, so we can agree on it before
you do the work.

## Say if you used AI

AI tools are welcome here. This project was built with one. **If AI helped with your contribution, you
must say so in the pull request.** That covers code, tests and documentation, whether AI wrote all of it
or part of it. Simple autocomplete, such as finishing a variable name, doesn't count.

Please include:

- **That AI was used**, and roughly for what. This is required.
- **Which tool and which model**, if you know, for example "Claude Code, Claude Opus 5.6".

If the tool can add a credit line to your commits, such as `Co-Authored-By`, please leave it on.

However it was written, you are responsible for what you send: read it, understand it and test it.

## Before you open a pull request

- Make the Python environment (step 5 in the [README](README.md)) and run the checks under "Tests"
  there. They don't need a Discord token. GitHub runs them too.
- Add tests for what you change.
- Never include a token, a `.env` file, or real people's names or votes in
  tests or examples.

Contributions are under the same licence as the project, [AGPL-3.0-or-later](LICENSE).
