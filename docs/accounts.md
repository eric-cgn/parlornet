# Accounts, sign-in, sign-up and administration

Accounts are three separate pieces, each replaceable:

1. **Sign-in and sign-up methods** (how a player proves who they are, and how an account is made): two pluggable registries, run as one dialog the server drives. The operator picks one of each.
2. **Account management** (`parlord/accounts.py`): players, sessions, sign-in keys for staying signed in, lockouts, suspending, resetting, deleting.
3. **The admin panel**: configures the server from what is installed.

The table host only ever sees a player id and a display name; games see seat numbers. The threat model, the trust boundaries and the reasons behind this design are in docs/security-design.md.

## Methods

**Sign-in methods**, checked at every sign-in:

| Method | Credential | Recovery |
|---|---|---|
| `none` | the name alone; anyone may be anyone (a LAN, a festival) | - |
| `password` | a password the player chose, stored as a salted scrypt hash, or a temporary password the server mailed or the operator gave (below) | with an address on file: answer `reset` at the password question, and a temporary password goes by mail to that address; the old password keeps working until the temporary one is used. Without an address, the operator's reset gives a temporary password and the old one stops working |

**Sign-up methods**, which make the account and set up what the sign-in method needs:

| Method | Steps |
|---|---|
| `none` | nothing: the name is claimed |
| `password` | choose a password, type it again |
| `email` | give an address. The server makes a pending account and mails it a temporary password; the dialog then asks for that password, which can also be typed at a later sign-in. The first sign-in with it confirms the account and asks at once for a password of the player's own, typed twice. An address that already has a name gets a notice instead ("someone asked to sign up with this address; your name is ..."), and the dialog goes on exactly as for a free address, so it never tells whether, or to whom, an address belongs. An address gets one sign-up email in 7 days, and at most a set number of pending accounts wait at once (Sign-up limits, below) |

Verification is always a value typed back (the mailed password), never a link to click.

The pairs that work are `none` + `none` (a festival), `password` + `password` (the container's default) and `password` + `email` (a server open to the internet). Anything else is refused: sign-in `none` needs nothing set up, and sign-in `password` needs a sign-up that sets one. The admin menus refuse such a pair with the reason (changing the sign-in method brings the sign-up it needs); a pair from the command line that cannot work falls back to the sign-in method's usual sign-up with a warning in the log.

The greeting names both in the fields `AUTH=password` and `SIGNUP=email` after the server's name, with a TAB between fields, and it adds `LABEL=...` only if the operator set a label of their own. A method added to either registry needs no change in the clients, because of the dialog below.

## Passwords and temporary passwords

**The rule.** A password a player chooses is 8 to 28 printable ASCII characters (spaces are kept inside, but not at either end) and uses at least three of four kinds of character: lowercase letters, capital letters, digits and symbols, where a space counts as a symbol. A password that breaks the rule is refused with the reason in plain words, such as "That password uses only two of the four kinds", followed by the rule, and the question is asked again. The same rule holds at a sign-up, at a change (`PASSWORD`) and after a temporary password.

**Temporary passwords.** The server makes one for a sign-up by email, for a forgotten password (`reset`) and for the operator's reset. It is three groups of four lowercase letters and digits, such as `abcd-efgh-jkmn`, from an alphabet without look-alike characters (no 0, o, 1, l or i), about 59 random bits. Case, spaces and dashes do not matter when it is typed, so it is easy to read off a mail and type on an old keyboard. It works for 24 hours. Only its scrypt hash is stored, with the time it stops working. Signing in with it asks at once for a new password, typed twice, before the player is signed in, and the new one may not be the temporary one again. While a name is locked after wrong answers, a temporary password is still checked, so a player whose name is under attack can recover by mail.

**Pending accounts.** Sign-up `email` makes the account as soon as its mail step is done, as a pending account: it holds the name, keeps the address and the hash of its temporary password, and has no password of its own. Signing in with the temporary password confirms it. A pending account that nobody signs into within 24 hours is deleted by the core's sweep (every 10 seconds), and its name is free again. Until it is confirmed, `reset` does nothing for it (it is checked as a wrong password), so the only way in is the mailed password.

**Forgotten passwords.** Answering `reset` at the password question of a confirmed account with an address on file mails a new temporary password there. The old password keeps working until the temporary one is used, so a stranger who asks for a reset changes nothing for the owner. The operator's reset is different: it gives the operator a temporary password to pass on, and the old password stops working at once.

## Wrong answers

Every wrong answer counts toward the name's lockout: a wrong password, a wrong temporary password, or a sign-in key the server does not take (Staying signed in, below). The first two wrong answers in a row are only refused (`ERROR WRONG Wrong password; try again`). The third locks the name for 1 minute and the fifth for 15 minutes, and the wait grows by the same factor each time to at most 4 hours. The count survives restarts, and each 8 hours without a wrong answer halve it. A refusal with a wait carries it for programs: `ERROR LOCKED wait=60 Wrong password; try again in 60 seconds`. A right answer clears the count, and so does a right temporary password (the mailbox is proven).

**Budgets per address and for the server.** A wrong answer for a name its client address has not signed in from in the last 30 days also counts against that address (12 a day) and the whole server (48 a day); once either is spent, untrusted addresses are refused before anything is checked (`ERROR LOCKED wait=N Too many wrong answers from your address`, `ERROR BUSY wait=N Too many wrong answers on this server; try later, or answer reset`). An address a player signed in from is never held up by them. docs/security-design.md has the arithmetic.

**A locked name can still recover by mail.** While a name with an address on file, or with a temporary password that still works, is locked, `SIGNIN name` still asks the question, with a note that sign-in waits and, where there is an address, that `reset` gets a new password by email now. Until the wait is over only `reset` and the temporary password are checked; any other answer is refused without being checked. Recovery has its own limits instead: 2 recovery mails a day for one name asked from one client address, the mail caps below, and temporary passwords of about 59 bits. From an address the player signed in from before, the shared caps for the name and its address do not apply, so strangers asking for it cannot use up its owner's recovery. A name without an address is recovered by the operator.

## The dialog: sign-in, sign-up, recovery

**Sign in and New account are separate.** `SIGNIN name` signs in a name that has an account and refuses one that has not (`ERROR NOPLAYER`); `REGISTER name` makes a new account and refuses a taken name (`ERROR NAMEINUSE`). So a mistyped name at a sign-in never becomes an account. There is no request that does either. The words `new` and `guest` are reserved: some frontends take them at their login prompt to start a sign-up (telnet's `new`, FIBS's `guest`), so the core refuses them as names under every method (`ERROR RESERVED`), whichever request asks. So are names that would pass for the server or its staff in a chat: `parlornet` (Networdz shows the parlor's lines under ParlorNet), the server's own name, `admin`, `administrator`, `sysop`, `system`, `server`, `operator`, `moderator`, `staff`, `root` and `unknown`.

**New names.** A name is 1 to 12 letters, digits, `-` and `_`, and a new account's name also has at least one letter and has `-` and `_` only between letters or digits: `amy`, `Amy-Lee`, `r2_d2` and `9lives`, but not `1234`, `_amy`, `amy-` or `a--b`. The letter keeps a name from reading as a table number in commands that take either (`/join 12`, FIBS's `join`), and the rule for `-` and `_` keeps names tidy, and the web, telnet and FIBS sign-ups say so (`auth.NEW_NAME_RULE`). A name outside the rule is refused at the sign-up and again when the account is made (`ERROR NAMERULE`). Accounts made before the rule keep their names and sign in as always.

| Frontend | Sign in | New account | A name with no account at the login |
|---|---|---|---|
| web (6500) | Sign in (`/login.htm`): the name, and the credential box unless the server signs in by name alone (`SIGNIN`) | New account (`/signup.htm`): the name wanted, then the sign-up steps as pages (`REGISTER`) | "There is no account named x here", with a link to New account |
| telnet (6502) | `Login (your name, or "new" for a new account):` with a name (`SIGNIN`) | `new` (any case), then the name wanted, then the steps (`REGISTER`) | "There is no account named x here. To make one, type new at the Login prompt." |
| IOS (6503) | the name and password at the login (`SIGNIN`) | the same: a free name runs the sign-up in the client's window (`REGISTER` after `ERROR NOPLAYER`), with its own questions (y/n and the address under `email`, the password typed again under `password`) | signs up |
| FIBS (6505) | the name and password at `login:` (`SIGNIN`) | `guest`, then `name x` and the steps (`REGISTER`) | "There is no account named x here. New here? Log in as guest." |
| Outland (6506) | the Gateway's account name and password (`SIGNIN`) | on the web or by telnet | `ERROR NOPLAYER`, with a pointer to the web and telnet |
| DOoM (6507) | `connect name password` (`SIGNIN`) | `request name`, then the steps as prompts (`REGISTER`) | "There is no player named x here. To make an account, enter `request x'." |
| GameMaster (6508) | the name and the server's steps typed in the ParlorNet rulebook's window (`SIGNIN`) | on the web or by telnet | "There is no account named x here", with a pointer to the web and telnet |
| NetBoxes (6512) | the player name and password of the game's Join dialog (`SIGNIN`) | on the web or by telnet | the reason in the program's chat window, then the connection closes (NetBoxes shows no join denial) |
| batnav (6514) | `/signin name password` sent as a message from the client (`SIGNIN`); under sign-in `none`, the name the client sent when it connected (`SIGNIN`) | on the web or by telnet | "There is no account x here. Make one on the web site or by telnet first." |
| Awale (6515) | `!signin name password` in Write to group (`SIGNIN`); under sign-in `none`, the name of the program's Network setup | on the web or by telnet | "There is no account x here. Make one on the web site first." |
| ICDS (6518) | the name and password at `login:` in xcheckers' terminal (`SIGNIN`) | `guest`, then the name wanted and the steps (`REGISTER`) | "There is no account named x here. New here? Log in as guest." |
| NetLuff (6517, 1744) | `/signin password` in the chat box for the name NetLuff sent, or `/signin name password` (`SIGNIN`) | on the web or by telnet | "There is no account x here. Make one on the web site first." |
| Networdz (6516) | `/signin name password` in the program's Chat window (`SIGNIN`) | on the web or by telnet | "There is no account x here. Make one on the web site first." |
| Worthy Opponent (6519) | `/signin password` in the Talk window for the name the program sent, or `/signin name password` (`SIGNIN`) | on the web or by telnet | "There is no account x here. Make one on the web site first." |
| RSCARDS (6520) | the name in the first field, then each step the server asks in the same field, a password typed unseen (`SIGNIN`) | the same: a free name runs the sign-up in the fields (`REGISTER`) | signs up |

Under sign-in `none` a name is the whole sign-in and nothing can be lost to a typing mistake, so FIBS and Outland logins take a free name (`SIGNIN`, then `REGISTER` after `ERROR NOPLAYER`); the web and telnet keep Sign in and New account apart there too.

**The first sign-in with a temporary password** asks for a new password before anything else, so it needs a frontend that can ask a further question. The web, telnet, ParlorNet Play (`/play/`), IOS and FIBS clients (in the client's window), xcheckers (in its terminal), DOoM, the ParlorNet rulebook's window in GameMaster and native clients on 6501 all ask for it. The Outland Gateway, NetBoxes' Join dialog, batnav's message window, NetLuff's chat box and Networdz's Chat window cannot: their sign-in with a temporary password is refused with "Sign in on the web or by telnet first to choose your password." The temporary password still confirms a pending account there, and it keeps working on the web or by telnet until its 24 hours are up.

The server drives every flow a step at a time, and every step is one of a few generic kinds. Any server extension that can show a line of text and read one back can run them, so a player can sign up from a 1997 Mac client as well as from the web:

| Kind | On the wire | What a server extension does |
|---|---|---|
| info | `INFO text` lines before an `ASK` (74 characters each) | show the lines |
| ask | `ASK field label` | show the label, read a line, send `ANSWER field value` |
| secret | `ASK field label secret` | the same without echo |
| confirm | `ASK field label yn` | a yes/no question; answer `y` or `n` |
| done | `OK ...` | signed in (see Credentials and sessions) |
| refused | `ERROR code [wait=N] text` | show the text; `wait` is the seconds before trying again |

An `ASK` may also carry `cred`: it asks for the account's credential (the password) or for a password being chosen at sign-up. It may also carry `new`: a new password is being chosen. A question flagged `new` but not `cred` (the new password after a temporary one, and its confirmation) is never answered with a password a client took at its login screen. Info lines that only help (such as "Forgot it? Answer reset ...") are sent as `INFO` too but are optional: a server extension that cannot show them still gets the question.

The password travels by mail, never through the server extension, and nothing but lines of text passes through it. So an email sign-up works on a text-only client:

    > REGISTER^Itia
    < INFO^INew account: tia.
    < INFO^IWe email you a password to sign in with; then you choose your own.
    < ASK^Iemail^IEmail address
    > ANSWER^Iemail^Itia@example.org
    < INFO^IWe emailed a password for tia to tia@example.org.
    < INFO^IIt works for 24 hours. Type it here, or sign in with it later.
    < INFO^IIf you haven't received the email, it may take a while;
    < INFO^Iyou can ask again after 7 days.
    < ASK^Ipassword^IPassword from the email^Isecret
    > ANSWER^Ipassword^Iabcd-efgh-jkmn
    < INFO^IThat was a temporary password. Choose a password of your own now.
    < INFO^IA password needs at least 8 characters (at most 28) and at least three of
    < INFO^Ithese four kinds: lowercase letters, capital letters, digits and symbols.
    < ASK^Ipassword^INew password^Isecret^Inew
    > ANSWER^Ipassword^ITia plays 1997
    < ASK^Iconfirm^IType it again^Isecret^Inew
    > ANSWER^Iconfirm^ITia plays 1997
    < OK^I-

A password sign-up and sign-in:

    > REGISTER^Ibo
    < INFO^INew account bo: choose a password.
    < INFO^IA password needs at least 8 characters (at most 28) and at least three of
    < INFO^Ithese four kinds: lowercase letters, capital letters, digits and symbols.
    < ASK^Ipassword^IChoose a password^Isecret^Icred^Inew
    > ANSWER^Ipassword^IBo secret 1
    < ASK^Iconfirm^IType it again^Isecret^Icred^Inew
    > ANSWER^Iconfirm^IBo secret 1
    < OK^I-
    > SIGNIN^Ibo                                (another time)
    < ASK^Ipassword^IPassword^Isecret^Icred
    > ANSWER^Ipassword^IBo secret 1
    < OK^I-

`PASSWORD` (signed in, sign-in `password`) runs the change flow: current password, new password, the new one again; the player's other sessions end.

`SIGNIN name password=x` answers the password question at once, and a key does with `key=` (Staying signed in, below). Under sign-in `none` both are ignored. A line is at most 127 characters, so the longest password of 28 characters fits with the name, `caps=` and a key. Server extensions never send a password this way.

**Server extensions never volunteer a credential.** A server extension signs in with the name alone. If its client supplied a password with the login (the IOS or FIBS password, the Outland Gateway's password, the web form's field), that value answers only a question flagged `cred`, and only the first one; every other question is asked with the server's own label. If the server asks nothing (sign-in `none`) or nothing flagged `cred` (the confirm, the address and the mailed password of an email sign-up), the supplied value is dropped: never sent to the core, logged or kept.

**What a server extension can show.** A server extension declares the kinds it can show with the option `caps=` of `SIGNIN` or `REGISTER`, one letter for each kind: `t` for `text`, `s` for `secret`, `y` for `yn` and `i` for `info`. Without `caps=` all four are assumed. A fifth letter, `m` for `more`, says that the extension reads a long text a page at a time, which makes the agreement question offer it the answer `show` (it is never assumed). When the next step needs a kind the server extension did not declare, the server refuses it with `ERROR CANNOT this client cannot show the next step; use the web or telnet`. When that step is the agreement question (The agreement step, above), the refusal is `ERROR AGREE To create an account, sign up on the web or by telnet first.` When that step is the new password after a temporary one, the refusal is `ERROR NEWPASS Sign in on the web or by telnet first to choose your password.` instead.

| Server extension | Declares | Sign-in | Sign-up and recovery |
|---|---|---|---|
| web (6500) | all | POST forms: the welcome form's password field answers the credential question; other steps are pages (info paragraphs, a text or password box, Yes/No) | yes |
| telnet (6502) | all | lines and prompts, secrets not echoed | yes; `P` (or `password`) in the menu changes the password |
| IOS (6503), e.g. Reversi The Eclipse | all | the IOS password answers the credential question; with none, it is a prompt with the server's label (`Password: `) in the client's window, which Eclipse forwards while it waits for the first `<ios>` line; the new password after a temporary one is asked there too | yes, in the same window before the lobby: a free name runs the sign-up flow (`REGISTER` after `ERROR NOPLAYER`) |
| FIBS (6505): MacFIBS, FIBS/W, xfibs, CLIP | all | the password answers the credential question; other steps are prompts | yes, after `guest` and `name x` (the login itself only signs in) |
| DOoM (6507): BobGrid, telnet and MUD clients | all | the password answers the credential question; other steps are prompts | yes, with `request name` (the `connect` line itself only signs in) |
| Outland Gateway (6506) | `secret` | the password in the Gateway's login packet answers the credential question; a temporary password is refused with the pointer to the web or telnet (`ERROR NEWPASS`) | no: a name with no account is refused (`ERROR NOPLAYER`) with a pointer to the web or telnet, where accounts are made |
| GameMaster (6508), in the ParlorNet rulebook's window | all | every step is a question in the window, answered in its field | no: a name with no account is refused with a pointer to the web or telnet |
| NetBoxes (6512), in the game's Join dialog | `secret` | the Join dialog's password answers the credential question; a temporary password is refused with the reason in its chat window, and the parlor's reason is logged | no: a name with no account is refused the same way |
| batnav (6514), in the client's message window | `secret`, `info` | the password typed after the name answers the credential question; a temporary password is refused with the pointer to the web or telnet | no: a name with no account is refused with a pointer to the web and telnet |
| Awale (6515), in Write to group | `secret`, `info` | the password typed after the name answers the credential question; a temporary password is refused with the pointer to the web or telnet | no: a name with no account is refused with a pointer to the web |
| ICDS (6518): xcheckers, terminals | all | the password answers the credential question; other steps are prompts in the terminal | yes, after `guest` (the login itself only signs in) |
| NetLuff (6517, 1744), in the program's chat box | `secret`, `info` | the password typed after `/signin` answers the credential question, for the name NetLuff sent or the one typed; a temporary password is refused with the pointer to the web or telnet | no: a name with no account is refused with a pointer to the web |
| Networdz (6516), in the program's Chat window | `secret`, `info` | the password typed after `/signin` and the name answers the credential question; a temporary password is refused with the pointer to the web or telnet | no: a name with no account is refused with a pointer to the web |
| Worthy Opponent (6519), in the program's Talk window | `secret`, `info` | the password typed after `/signin` answers the credential question, for the name the program sent or the one typed; a temporary password is refused with the pointer to the web or telnet | no: a name with no account is refused with a pointer to the web |
| RSCARDS (6520), in the front end's input fields | all | every step is a question above the field, answered in it; a secret one is typed into a field drawn in one color | yes: a free name runs the sign-up flow (`REGISTER` after `ERROR NOPLAYER`) |
| native clients (6501) | all unless they send `caps=` | as the protocol | as the protocol |

The shared helper for line-based adapters is `sign_in_lines` in `adapters/common.py`: an adapter gives it the name, the client's password, a `prompt(label, secret)` and a `show(lines)`, or neither if its client cannot be asked anything after its login.

## The agreement step

A server can ask each new player one question before it makes the account. The question says that the player must be of an age, or must agree to the site's terms and privacy statement, or both. The player agrees by typing the word `yes`. The step comes after the other sign-up questions, such as the password or the email address, and before the account exists. Under sign-up `email` it comes after the address and before the mail goes, so an answer of no sends no mail and leaves no pending account.

**When the server asks.** It asks when the site has a terms page (`pages/terms.htm`, deploy/README.md, A site of your own) or when the setting `signup.min_age` is 13, 16 or 18. It asks nothing otherwise, so a server without site data signs people up exactly as before. The setting `signup.min_age` is 0 by default, which means no age wording. It accepts only 0, 13, 16 and 18. The admin menus offer those four in a list (Sign-in, then Age and terms). In the settings file and in the environment (`PARLOR_SIGNUP_MIN_AGE`) any other value is ignored, the log says so, and 0 stays. The menus come first, then the settings file, then the environment, as for the other settings.

**The words.** The wording is fixed. It is one table in `parlord/agreement.py`, keyed by language, and the operator cannot write a question of their own. The table has three templates, and only the age and the terms page's address are put into them. The explanation comes as `INFO` lines, then the question follows. Every `INFO` line is at most 38 characters, so it fits the 40 columns of the 8-bit clients, and the address always has a line of its own.

| The server has | `INFO` lines | Words beside the web form's box |
|---|---|---|
| a terms page and an age | `You must be 13 or older and agree`, `to the terms and privacy statement.`, `You can read them at:` and ADDRESS | `I am 13 or older and agree to the terms` |
| a terms page and no age | `You must agree to the terms and`, `privacy statement.`, `You can read them at:` and ADDRESS | `I agree to the terms` |
| an age and no terms page | `You must be 13 or older.` | `I am 13 or older` |

The question's label is `Type yes to agree to the terms` for all three. A client that reads long text a page at a time (see The answer show, below) is offered `Type yes to agree to the terms or show`. Both labels are short enough for a 40-column screen with the colon and space that follow them. The question is `ASK agree label`, a plain text question with no `yn` flag, so a client answers it as it answers any typed question:

    > REGISTER^Itia
    < INFO^INew account: tia.
    < ASK^Ipassword^IChoose a password^Isecret^Icred^Inew
    > ANSWER^Ipassword^ITia plays 1997
    < ASK^Iconfirm^IType it again^Isecret^Icred^Inew
    > ANSWER^Iconfirm^ITia plays 1997
    < INFO^IYou must be 13 or older and agree
    < INFO^Ito the terms and privacy statement.
    < INFO^IYou can read them at:
    < INFO^Ihttps://games.example.org/terms.htm
    < ASK^Iagree^IType yes to agree to the terms
    > ANSWER^Iagree^Iyes
    < OK^I-

**The address.** ADDRESS is the terms page's address as `SERVICES` gives it in its `TERMS` line (docs/protocol.md, Terms page). It is the web extension's address, the web site's address and `/terms.htm`, and the core cannot shorten it. The explanation puts it on a line of its own, whatever its length. A 40-column screen holds 38 characters on a line without trouble, so the address fits when it is at most 38 characters long. With `https://` and a host name that means a host name of at most 20 characters (8 + 20 + 10 for `/terms.htm`). A longer address is cut at the protocol's line limit and wrapped or cut by a client, and a client that cannot wrap it shows it over two rows. Set `web.public_url` to a short address when the 8-bit clients are your players. When the web site has no address to give, the lines leave out `You can read them at:` and the address.

**The answers.** Only the word `yes` makes the account, in any case and with spaces around it. `y` does not, and neither does anything else. `n`, `no` or an empty answer (`ANSWER agree` with nothing after it) ends the sign-up with `ERROR CANCELLED No account was made. An account needs the answer yes.` and makes nothing. Any other answer is asked again, with the explanation lines in front of the question each time, and after three such answers the sign-up ends with `ERROR AGREE No account was made. The question needs the answer yes.` A connection that stops answering makes no account either. So a client that never declared what it can show, and then does not answer, cannot sign anyone up by accident.

**The answer show.** The answer `show` (or `view`) sends the full text of the terms page and then asks the same question again. It is offered only to a connection that can read a long text a page at a time: a client on the public port that has sent `PAGE` with a size, or a server extension that declared the letter `m` in `caps=` (a server extension cannot send `PAGE`). That connection gets the label `Type yes to agree to the terms or show`. The reply to `show` is the page's text as `TEXT` lines, then the explanation `INFO` lines, then `ASK agree` again, so the explanation is the last thing before the question. A client that pages gets the `TEXT` lines in pages, as every long reply (docs/protocol.md, Paged replies). A long text is never sent as `INFO` lines, because `INFO` lines scroll off a screen. A `show` does not count as a wrong answer, and one question accepts five of them. The sixth gets the question again with no text and counts as a wrong answer. A connection that is not offered `show` and sends it anyway gets the question again with the explanation, which has the address, and the answer does not count as wrong either until the sixth. A server whose core has no text for the page (`--terms`) offers no `show`.

**The text and the commands.** The terms page is HTML, and the web extension serves it. The core reads the same file for its plain-text version (`--terms FILE`, which `deploy/start.py` gives the site directory's `pages/terms.htm`). It turns the page into lines of at most 73 characters: the title and each heading as a line, each paragraph wrapped, each list item with a dash, each link as its text and its address in parentheses, and nothing else. Its placeholders such as `{name}` are filled in as the web page fills them. The request `GET terms` gives these lines, and `GET motd` gives the message of the day in the same way . The shared command `/terms` shows the text next to `/motd` for every console that offers it. A long text goes out as a paged reply, and the telnet extension shows it a screen at a time (see the table below).

**Clients that cannot answer.** A client that declared with `caps=` that it cannot show `text`, or lines of `info`, gets `ERROR AGREE To create an account, sign up on the web or by telnet first.` where the question would be. It works as `ERROR NEWPASS` does for a new password. The client shows the text, and the player signs up on the web or by telnet, then signs in from the client as usual.

**The record.** The account keeps the time of the agreement and a short hash of the terms page's text, 12 hexadecimal digits of its SHA-256, in the columns `agreed_at` and `agreed_hash` of the `players` table. The core hashes the page's text itself, and a server with an age and no terms page records the time and no hash. A database from before the step gains the columns when the server starts and keeps everything it held. Accounts made before the step are not asked again, and a sign-in asks nothing. The admin menus show the time and the hash on the account's screen (Accounts), and deleting the account deletes them.

**Which clients can sign up with it.** Checked in the source of each program, and run against a live server for the clients this repository serves (`tests/test_agreement_clients.py`). Only the clients that sign up at all are affected. A client that only signs in is unaffected, because its players already sign up on the web or by telnet.

| Client | Signs up here | What the player sees | Reading the terms |
|---|---|---|---|
| web (6500) | the New account form | the sentence `Read the terms and privacy statement first.`, which links the terms page, and a box with the words of the table. There are no `INFO` lines. The box submits `yes`, and without it no account is made | the link opens the page |
| telnet (6502) and the dial-in lines | `new` at the login | the explanation lines, which stay above the question, then `Type yes to agree to the terms or show (or press Enter to stop):` | `show` and `/terms` show the text a screen at a time, with `-- more -- (Enter for more, q to stop)` after each 23 lines (the terminal's height, 24 without NAWS) |
| ParlorNet Play (6513) | its sign-up form | the card of the step shows the `INFO` lines as one paragraph above the label and a text box of 64 characters. The lines come with each asking, so a second try shows them again | Play sends `caps=tsyim`, so the label offers `show`. A Read the terms button answers it, and the `TEXT` lines open in a window that scrolls. Play never sends `PAGE` |
| ParlorNet for the C64, C128, Apple IIe and Apple IIgs (6501) | `new` at the name prompt | every `INFO` line scrolls in a window of 22 rows, 40 columns wide, and stays above the prompt `Type yes to agree to the terms or show:`, where a line editor takes up to 64 characters | the clients send `PAGE` and are offered `show`. They show the `TEXT` lines on a screen of their own, a screen at a time, and Esc skips the rest. The question comes again after the text, and Esc at the question sends `no` |
| ParlorNet rulebook in GameMaster (6508) | only under sign-in `none` (`SIGNIN`, then `REGISTER`) | the `INFO` lines go to the 4-row note area beside the question's field, so at most four lines show, which is enough for every template | no `show`: the rulebook sends neither `PAGE` nor `caps=` |
| IOS clients such as Reversi The Eclipse (6503) | a free name at the login | the lines, then `Type yes to agree to the terms:` in the client's window, which scrolls | no `show`: the explanation carries the address |
| FIBS clients: MacFIBS, FIBS/W, xfibs, CLIP (6505) | `guest`, then `name x` | the lines, then `Type yes to agree to the terms:` as a prompt | no `show` |
| xcheckers by ICDS (6518) | `guest` | the lines, then `Type yes to agree to the terms:` in its terminal | no `show` |
| DOoM clients such as BobGrid (6507) | `request name` | the lines, then `Type yes to agree to the terms:` as a line of its own | no `show` |
| RSCARDS (6520) | a free name in the first field | the lines above the field on the sign-in screen, which holds five, so all four lines of every template show | no `show` |
| Outland (6506), NetBoxes (6512), batnav (6514), Awale (6515), NetLuff (6517), Networdz (6516), Worthy Opponent (6519) | no, on the web or by telnet | unaffected, because they only sign in. Under sign-in `none` a free name would start a sign-up, and they would get `ERROR AGREE` with the pointer to the web or telnet | not offered |

## Blocked words

A server can refuse names that contain words the operator does not want. The feature is off until the site directory has a file named `blocked-words.txt` that lists at least one word. ParlorNet ships no list. `deploy/blocked-words.example.txt` is a sample that holds only comments, and the operator writes the words.

**The file.** It is UTF-8 text with one word or phrase on each line.

- A line that starts with `#` is a comment, and blank lines are skipped.
- A line that starts with `+` is an exception. The rest of the line is a name or a piece of a name that is allowed.
- An entry with fewer than three characters once it is folded is left out, because it would match almost every name. The log names the line number and never the text.
- The file may be up to 512 KB and hold up to 20,000 entries.

The core reads the file when it starts, so a change takes effect after a restart. With the container image the file is `blocked-words.txt` in the site directory (deploy/README.md), and the core must be able to read it. The admin menus have no action that reads it again. A file that cannot be read is named in the log, and then no word is blocked.

**What is checked.** A name is checked when a player chooses it, which is at sign-up on every way in. The check runs after the name has passed the rules for names and before the sign-up asks for a password or an address. It comes after the limit on sign-ups from one client address (Sign-up limits), so every try counts against that limit and trying names is slow. The accounts component checks the name once more when it makes the account. A player who already has an account keeps it and signs in as before, even when a word is added to the list later. ParlorNet has no request to rename an account, so sign-up is the only place where a name is chosen.

**How a name is compared.** The name and every entry in the file are folded the same way. A name is refused when its folded form contains the folded form of a blocked word.

1. Accents go. The text is decomposed (NFKD) and the combining marks are dropped, so `ö` becomes `o`.
2. Capitals become small letters.
3. Look-alike digits and signs become the letter they stand for, from the table below.
4. Every character that is not a letter or a digit goes. That includes `-`, `_`, spaces and dots, so the word `zork` is found in `z-o_r-k`.

| Becomes | From |
|---|---|
| `a` | `4`, `@` |
| `b` | `8` |
| `e` | `3` |
| `g` | `6`, `9` |
| `i` | `1`, `l`, `!` |
| `o` | `0` |
| `s` | `5`, `$` |
| `t` | `7`, `+` |
| `z` | `2` |

The letter `l` is in the `i` row because `1` and `!` look like both an `i` and an `l`, so the two letters count as one. The entries are folded the same way, so a word with an `l` matches a name that has an `i`, an `l` or a `1` in its place. A name has only letters, digits, `-` and `_`, so the signs in the table matter only for the entries in the file.

**Words inside longer names.** A name is short, so a word anywhere in it is a hit. That refuses innocent names that happen to contain a word, which is the Scunthorpe problem. The exceptions are the way out. Before a name is compared, every piece of it that matches an exception is cut out, the longest exception first, and nothing matches across the cut. With the exception `+scunthorpe`, the name `scunthorpe` passes even when the list holds a word that is part of it. The name `scunthorpecunt` still has the word left after the cut, so it is refused.

**An example.** A site directory has this `blocked-words.txt`:

```
# words for this server
zork
plugh
+zorkmid
```

| Name | Result | Why |
|---|---|---|
| `ann` | accepted | it holds no word |
| `Z0rk` | refused | it folds to `zork` |
| `x-p-l-u-g-h` | refused | the separators go, and `xplugh` holds `plugh` |
| `pIugh` | refused | a capital `I` folds to `i`, as the `l` in `plugh` does |
| `zorkstone` | refused | the word is inside a longer name |
| `zorkmid` | accepted | the exception is cut out first |
| `zorkmid-zork` | refused | `zork` is left after the cut |

**What the player sees.** Every refusal says "The system did not accept that input." and nothing else. On the public port and the extension channel it is `ERROR REFUSED The system did not accept that input.` (docs/protocol.md). The web, telnet and the line programs (IOS, FIBS, Outland, ICDS and the others) show that sentence alone, and Play and GameMaster pass the core's line on. The reply does not say which word matched, or that a list exists. A name that breaks the rules for names keeps its own specific error: the letters, digits, `-` and `_` that are allowed, the length, the letter every new name needs, a reserved word or a taken name.

**What the check does not catch.** It does not catch a misspelling that the file does not list, a word with letters repeated or left out (`zoork`, `zrk`), a word in a language that the list lacks, or a name that only sounds like a word. It does not look at what players say in chat (docs/chat-commands.md describes the chat modes), at profiles or at any other text. The operator writes the list for the names that should be stopped.

**Counts and logs.** The daily summary counts the refusals of the day by the kind of input, which is `name` for this list, and never shows the text (docs/alerts.md). The server logs no refused text. The IOS, FIBS, Outland, ICDS, NSP and NetLuff extensions log the name a client typed at login only after the player is signed in.

**One check for every kind of input.** The core has one function for it, `Inputs.check(kind, text)` in `parlord/inputcheck.py`. It asks each provider in turn. A provider is an object with a method `refuses(kind, text)`, and the list of blocked words is the built-in provider. A provider for another kind of field is one more object added to the check, and the places that call it stay as they are. Sign-up passes the kind `name`, and `PROFILE SET machine` passes the kind `machine`. No other field is checked. After the providers, the same function calls the hook `assess_user_input`, which the next section describes.

## Judging input with your own code

A server can hand the names and machine lines that players enter to a function of its own, for example one that asks a moderation service. The function is optional, and ParlorNet ships none.

**The function.** It is `assess_user_input(field_type, input_value)` in `parlord/inputcheck.py`. `field_type` is `name` for a new account's name or `machine` for the machine line of a profile. `input_value` is the text. The function returns `False` to refuse the text, and anything else accepts it. A refusal is the same as any other refusal of the input check: `ERROR REFUSED The system did not accept that input.`, counted by kind in the daily summary and never logged with the text. The core calls the function only after the blocked-words list has accepted the text. For a name it runs after the rules for names and the sign-up limit, as the blocked-words list does.

**The built-in function** does only the default check, `default_assess_user_input`. For the type `machine` the text must be at most 40 printable ASCII characters, which is `Limits.claim_len`. Every other type is accepted. `PROFILE SET machine` cleans the text as before and cuts it at 40 characters (tabs and unprintable characters become spaces, runs of spaces become one), and then checks the text that it would keep. So the check sees what other players would see, and the built-in check accepts every machine line that reaches it. The limit of 40 characters is unchanged.

**Replacing it.** A deployment may do either of these.

- Set `PARLOR_ASSESS_FILE` (or give the core `--assess-file`) to a Python file inside the container, such as `/custom/_assess.py` in the directory that `PARLOR_CUSTOM_HOST_DIR` mounts. The core loads the file when it starts and uses its function `assess_user_input` in place of the built-in one. A file that cannot be loaded, or that has no such function, is named in the log, and the built-in function stays. The analytics extension skips file names that start with `_`, so a file named that way is only for the core.
- Assign a function to `parlord.inputcheck.assess_user_input` before the core starts serving, as a patch does.

A replacement should call `inputcheck.default_assess_user_input(field_type, input_value)` first and return `False` when it does.

**An extension in `PARLOR_ADAPTERS` does not replace it.** The server extensions are separate processes that talk to the core over the extension channel, and the core never loads the files of the custom directory that the analytics extension reads. The file named by `PARLOR_ASSESS_FILE` is the exception. It runs inside the core's process with the core's rights, so it must be the operator's own code, and the operator should keep any key it needs in a file that only the container's user can read.

**What it is never asked.** Only the names and machine lines above go to the function. A report, which `REPORT` and the report form send, and every other text that a player sends never does, so a report always gets through.

**It cannot stall the server.** The core calls the function on a worker thread, never on the event loop. Sign-up runs on a worker thread already, and `PROFILE SET machine` hands the call to one. A replaced function also runs in a pool of four threads of its own, and the core waits for it at most 5 seconds. A function should give up after a few seconds and keep its calls to a service few, for example by remembering answers.

**A failure refuses the text.** The check is a gate, so a text that it could not judge does not get through. The text is refused with the same sentence as a real refusal when the function raises an exception, does not answer in 5 seconds or finds all four places taken. The core writes one line to the log for each, which never has the text. A function that fails in a way it can name, such as a service that does not answer, logs its own line and returns `False`. It also calls `inputcheck.assess_failed(why)`, where `why` is a few words such as `timeout`, `rate limit`, `http error` or `bad answer`.

**The operator is told.** Every failure, the core's own and the ones a function reports, is counted by its reason. The first failure of a reason is told at once, as the alert `input.check_failed` (docs/alerts.md) and as the analytics event of the same name (docs/analytics.md). The alert and the event say the reason and how many texts were refused for it since the last one. Later failures of that reason are only counted, and the count is told an hour after the last telling. So the operator gets at most one mail and one event an hour for each reason, and neither has the text.

**What leaves the server.** The function gets only the text and its type. What it does with them is the operator's business. A function that sends the text to another service gives that service every name and machine line that players enter, so the operator's privacy statement should name it.

## Credentials and sessions

After a successful check the accounts component creates a **session**, the same for every method including `none`:

- **On the extension channel** (docs/security-design.md: TLS 1.3, a pre-shared key per server extension) the reply is `OK sid`, where `sid` is 22 characters of `[A-Za-z0-9_-]` (128 random bits). Only its SHA-256 is stored. A server extension that serves many short requests (the web) resumes it on a new connection with `SESSION sid`; the session belongs to that server extension only and to the sign-in and sign-up pair in force (changing either ends every session).
- **On the public port** (6501, plain text for 8-bit clients) the session lasts as long as the connection and has no id; the reply is `OK -`. `SESSION` is refused there (`ERROR NOTFRONTEND`).
- **Expiry** (settings): idle `session.idle_secs` (default 7200 seconds, checked when resuming) and absolute `session.max_secs` (default 86400, also cuts off a live connection).
- **Ending**: `SIGNOUT` ends the current session and forgets its sign-in key, if it has one; `SIGNOUT all` ends every session of the player, live connections included (they get `ERROR SIGNEDOUT` on their next request), and forgets every sign-in key. A password change, a recovery, the operator's suspend, reset and delete end sessions too.
- **Wrong `SESSION`**: nothing is locked. A connection gets three tries, then `ERROR RATE`; the core counts failures per server extension in its log (counts only, never ids). The web also stops resuming for a client address after 10 failures in 10 minutes.

What server extensions do with sessions:

| Server extension | Session |
|---|---|
| web | cookie `pn=<sid>; Path=/; HttpOnly; SameSite=Lax`, with `Secure` when the page came over https, no expiry (ends with the browser); with Stay signed in, a second cookie for the sign-in key (below); for a browser that returns no cookie, `s=<sid>` in links, decided on the first page after sign-in (the redirect carries a one-time 60-second handle, not the session). Every page resumes with `SESSION`. Actions carry `x=` (an HMAC of the session id) against cross-site requests. "Sign out" (`SIGNOUT`) on every page, "Sign out everywhere" (`SIGNOUT all`) and "Change your password" in the lobby |
| telnet (and the dial-in extension's telnet calls), IOS, FIBS, Outland, DOoM, NetBoxes, batnav, Networdz, NetLuff, ICDS, Worthy Opponent, RSCARDS | the connection's own sign-in; `SIGNOUT` when the player leaves |
| Play | cookie `pnplay=<sid>; Path=/play/; HttpOnly; SameSite=Strict`, with `Secure` when `play.public_url` is https; the page gets a one-time 60-second handle after signing in over its WebSocket and trades it for the cookie (`POST /play/session`), so the session id never reaches the page. A reload resumes with `SESSION`. With Stay signed in, a second cookie for the sign-in key (below) |
| GameMaster | the sign-in on the ParlorNet rulebook's connection, which carries that Mac's games; each game's connections to the core resume it (`SESSION`). Sign out in the window (`SIGNOUT`), or closing it, ends it |

No server extension ever shows a credential, a session id or a sign-in key.

## Staying signed in

**Stay signed in** is a feature of the server that any client may offer, and every client uses it the same way. The 8-bit program has it among its settings and keeps the key on its disk (docs/design.md). The web's and Play's sign-in forms have a Stay signed in checkbox, and the browser keeps the key in a cookie. A client that cannot keep a little data of its own does not offer it. Telnet doesn't, because a telnet program has nowhere to keep a key, and neither does a 1997 game program whose login screen sends only a name and a password. No client has rules of its own for it.

1. **Asking for a key.** With Stay signed in on, the client signs in with the password as always, and right after that, on the same connection, it asks for a sign-in key for this computer (`KEY NEW`, with a label such as "Apple IIe"). The first successful sign-in gets the key, and the player is asked nothing more. The client keeps the key and never the password.
2. **Signing in with it.** Next time the client signs in with the name and the key (`SIGNIN name key=...`, one request), and the player is asked nothing.
3. **A refused key.** The server answers `ERROR NOKEY` when it does not take the key, because the key was forgotten, it expired or the password changed. The client then forgets the key and asks for the password. A refused key counts as one wrong answer.
4. **Signing out** always forgets the key, on that computer and on the server, whatever the setting. "Sign out everywhere" (`SIGNOUT all`) forgets every key.
5. **The player's list.** Each player can list the computers where they stay signed in, with each one's label, the day it was made and the day it was last used, and forget any of them or all of them (`KEY LIST`, `KEY DELETE`). The web's profile page (`/player.htm`, your own) shows the list with a Forget link for each and Forget them all. A session that signed in with a forgotten key ends.
6. **What else forgets them.** A password change (`PASSWORD`), choosing a new password after a temporary one (a recovery by mail or the operator's reset) and the operator's reset forget every key of the player. Deleting the account deletes them.
7. **Expiry.** A key unused for 90 days expires. Each sign-in with it starts the 90 days again. The setting is `keys.idle_secs` (seconds, default 7776000), in the settings file, as the sessions' expiry is.
8. **Lockouts.** A wrong key counts toward the name's lockout and the per-address and server budgets exactly as a wrong password does: the first two are refused, and the third locks the name for a minute. A right key still signs in while the name is locked, as a temporary password does, because nobody guesses a key of 128 random bits. A wrong key while the name is locked is refused with the wait and not counted again.
9. **Where it works.** A key works only where it was given. That is the public port, where the 8-bit programs sign in, or the server extension that asked for it, such as the web or Play. A key given to the web does not sign in on the public port or through Play.
10. **At most 20** keys a player (`ERROR LIMIT`), and none under sign-in `none`, where there is no password to stand in for.

The server keeps only a key's SHA-256, as it does for session ids, and compares keys in constant time. A key never goes in a URL, a page or a log, and no client shows it on screen. The reasons, the threats (a stolen key, a copied floppy) and what limits them are in docs/security-design.md, Staying signed in.

| Client | Where it keeps the key |
|---|---|
| the 8-bit program (public port, docs/design.md) | its settings file on its disk, with the name |
| web | `pnkey=name.key; Path=/; Max-Age=7776000; HttpOnly; SameSite=Lax`, with `Secure` when the page came over https. The web sets it when Stay signed in was checked at sign-in and clears it at sign-out. A visit with no session signs in with it and sets the cookie again, so its 90 days start over, as the key's do on the server. |
| Play | `pnplaykey=name.key; Path=/play/; Max-Age=7776000; HttpOnly; SameSite=Strict`, with `Secure` when `play.public_url` is https. The page gets a one-time handle for it and never the key. A reload with no session signs in with it, and the cookie is set again. |

## Who is online

A player with an account is signed up. A player is online only while they are signed in and doing something. Every who list shows only the players who are online, and leaves out the players who chose to appear offline (Appearing offline, below). That covers IOS `who`, FIBS `who` and `rawwho`, CLIP's who rows, DOoM's `who`, ICDS's `who`, the Outland lobby, the chat consoles' `/who` (chat-commands.md), telnet's `who` and plain menu, the web lobby's "Online now" line, and the protocol's `WHO`.

A player counts as signed in while they have a live connection on any frontend, or a web session that has not ended. Live connections include the public port, telnet, IOS, FIBS and Outland. A web session ends when the player signs out, when it expires, or when the operator or a password change ends it.

A player counts as active if their last activity was no more than `presence.idle` seconds ago. The default is 1800 seconds, which is 30 minutes. The operator can change it in the admin menus under Server, Idle time, to anything from 1 minute to 7 days, or in the settings file. A connection that stays open but idle stops counting once that time is up.

Activity means things the player does. Signing in counts. So do the requests `NEW`, `JOIN`, `LEAVE`, `INVITE`, `UNINVITE`, `RESIGN`, `MOVE`, `CHECK`, `UNDO`, `END`, `CHAT`, `PASSWORD`, `COMMAND`, `PREFS SET`, `PREFS DELETE`, `PROFILE SET` and `ACTIVITY`. Looking does not count. Frontends send `LIST`, `INVITATIONS`, `WHO`, `EVENTS`, `WATCH`, `GAMES`, `RULES`, `GET`, `TIME`, `PREFS GET`, `PREFS LIST`, `PROFILE`, `TOP` and `FEED` on their own every few seconds, so these requests never keep anyone online. Resuming a session with `SESSION` does not count either.

Some of a frontend's commands need no request to the core. Examples are a chat between two IOS players, `who`, or a FIBS toggle. For these, the server extension sends `ACTIVITY`. Telnet, IOS, FIBS, DOoM and ICDS report every key or line the player sends, and NetSprocket every chat line. Outland reports every record the player's Backgammon or Reversi program sends, and batnav every board, shot and message. Each of them sends `ACTIVITY` at most once every 30 seconds (`CoreClient.user_input` in `adapters/common.py`).

The web sends `ACTIVITY` for every page the player asks for. It does not send it for what a page fetches by itself. That means `/seq.htm`, which the page's script checks for news, and `/board.gif`. It also means the table page's own reloads, from the meta refresh or from the script, which carry `a=1` in the address.

The Outland adapter rolls the dice when its player's turn starts. That roll is a `MOVE`, so it counts as activity, but it only happens during a game the player is playing.

The bot is online whenever its process is connected, whatever it last did. Its lobby connection keeps each bot name signed in.

The server extensions that announce arrivals and departures work from the same list, which they check every few seconds. When a player passes `presence.idle` without activity, the others get the protocol's own departure notice. On FIBS that is "X logs out.", on CLIP it is line 8, on IOS it is `<ios> [X disconnected`, and on Outland it is a player-left record. When the player does something again, the others get the arrival notice: "X logs in.", CLIP line 7, or `<ios> [X(-) connected`. Only activity brings a player back and only the idle time takes them away, so the notices do not repeat back and forth.

An invitation to a player who is not online is kept like any other. It waits in the player's `INVITATIONS` until they accept or decline it, until it is withdrawn, or until it expires after an hour. `INVITE` answers `OK offline` instead of `OK`, so the inviter's frontend can say that the player is away. It answers the same for a player who appears offline.

### Appearing offline

A player who turns on the profile option `appear.offline` ("Appear offline") is signed in as always, and other players see them as offline. The option is off until the player turns it on. It is kept with the account, so it stays on after the player signs out and in again, and after a restart. Deleting the account deletes it. A suspended player is offline for everyone, and the option is kept for when they can sign in again.

What other players do not see while it is on:

- The player is not in `WHO` or in any list built from it. That covers the web lobby's "Online now" line, telnet's `who` and the plain menu, `/who` in every chat console, FIBS `who`, `rawwho` and CLIP's rows, IOS `who`, DOoM's `who`, ICDS's `who`, the Outland lobby and RSCARDS' online line. `/who NAME` says "not online". `WHO count=1` leaves them out.
- The notices that the server extensions work out from `WHO` do not name them. Other players get no "X logs in." or `<ios> [X(-) connected` when they sign in, and a player who was online and turns the option on is shown as leaving, as one who signs out is. When the player turns it off they are shown as arriving, once, as they are when they come back after being idle. In DOoM the Gaming Room's "Also here" line and its notice that a player logs off leave them out. A board is a table, so a player at one is seen there.
- An `INVITE` to the player is answered `OK offline`, as it is for a player who is signed out. The invitation waits for them in `INVITATIONS`. An invitation that `invites.known` turns down for them is not declined while they appear offline, because a decline that comes only while a player is online would show that they are.

What does not change:

- The player can browse, start and join tables, chat, play and use every page and command. They see themselves in the lists of who is online, marked as hidden ("(hidden)" on telnet and the web lobby, `hidden` on the `WHO` row).
- A table shows its players, so the players at a table the player sits at, and anyone who may see that table, still see them there. The lists of tables, `LIST player=NAME` and the table events show a seated player as they do for any player. Their profile is shown as it is for any player, and `stats.hidden` is a separate option.
- The server counts them as online in everything it decides for itself. The admin screens list them as online and mark them hidden, and the Status screen says how many are hidden. The count of players signed in at once (`players.online_max`), the analytics sample of who is here, the idle timeout, the rate limits and the time a player was last seen work as they do for any player. A check outside the server that asks whether anyone is on, such as the deployer's, reads that time and the open connections, and the option changes neither. A player who appears offline keeps a restart waiting like any other player.
- The mail about an invitation goes only to a player who is not signed in and active. A player who appears offline and is signed in sees the invitation live, so no mail goes.

Where a player turns it on:

- On the web, the profile settings page has the box "Appear offline".
- On telnet and any console that runs the shared commands, `/privacy appear offline` turns it on and `/privacy appear online` turns it off.
- Another client sends `PROFILE SET appear.offline on` or `off` (protocol.md, Privacy options). A client that has no switch for it does not offer the option, and its player sets it on the web or by telnet.

## Privacy options

Every player has three privacy options. All are off until the player turns them on, and with all off the server behaves as it always has. The core decides what each one does, so every client gets the same result. A server that mails invitations adds a fourth option, `mail.invites`, which works the other way round: it is on until the player turns it off (Invitation mail, below). The third option, `appear.offline`, is described under Appearing offline, above. A player changes them in one of three ways:

- On the web, the profile settings page (`/profile.htm`, linked from the lobby's Your account and from your own profile) has a checkbox for each, with a note under it.
- On any console that runs the shared commands, including telnet, `/privacy` shows them, `/privacy invites known` or `/privacy invites anyone` changes the first, `/privacy stats hidden` or `/privacy stats shown` changes the second, and `/privacy appear offline` or `/privacy appear online` changes the third. `/privacy mail on` and `/privacy mail off` change the mail option (chat-commands.md).
- Any other client sends the request `PROFILE` (protocol.md, Privacy options). ParlorNet Play's settings screen can offer the checkboxes with `PROFILE` and `PROFILE SET invites.known on|off`, `PROFILE SET stats.hidden on|off` and `PROFILE SET appear.offline on|off`, and `PROFILE SET mail.invites on|off` for the mail option where `PROFILE` lists it.

**`invites.known`: "Accept invitations only from players I have shared a table with."**

- When it is on, an invitation from a player who has never shared a table with the invited player is turned down for them. The inviter gets the usual answer to `INVITE`, which is `OK` (or `OK offline` when the invited player is not online), and the table shows `INVITE`. A few seconds later, while the invited player is online, it shows `UNINVITE ... declined`, as it does for a decline by the player. This is the same path that turns down the invitations of a player the invited player ignores (chat-commands.md, `/ignore`). Each client shows those events the way it shows any decline. The invited player sees nothing of the invitation in their invitations, their tables, their notices or the web lobby, and is told nothing. It cannot be used to sit at a private table.
- Two players have shared a table when both were seated at the same table at any time, now or before. The table may be public or private, open or finished, and standing up again does not undo it. Either one may be the bot, and the bot's open tables count like any others, so a player who sat down at the bot's table knows the bot.
- The record is made when a player sits down. Each player already seated there then knows the new one, and the new one knows each of them. Joining an open table or watching a table is never limited by this option. An invitation the player already holds stays when they turn it on.
- Each account keeps at most 200 players it has met (`Limits.met_max`), with the time they last shared a table. Past 200, the player met longest ago is forgotten, and their invitations are turned down again until they share a table with the player once more.
- Deleting an account deletes its record, and removes its name from the record of every other player, so that a new account with the same name starts as a stranger to everyone.
- An account made before the record was kept starts with the players it shared a game with in what the tables already show. Those are the games that were scored, which the server keeps for each account until it is deleted, and the tables still held. Games against the bot were never scored for the bot, so the bot is known only from tables still held. This is worked out once, when the server first starts with this version. After that the record grows as players sit down.

**`stats.hidden`: "Never show my statistics to other players."**

- The leaderboard (`TOP`, `/top`, the web's and Play's leaderboards) leaves the player out, and the ranks of the others close up. The player's profile (`PROFILE`, the web's profile page, `/score NAME`) shows only their name and the machine they play on, if they set one, and says that they do not show their statistics. It has no score, rank, counts of games, programs or machines, or latest turns. The score `/score NAME` gives becomes the sentence "ann does not show their score."
- The turns of the player are left out of the public activity feed (`FEED`, the Activity pages, and the latest turns on a profile). The server leaves the whole turn out, and does not try to cut the points out of its text, because the text comes from the game and may carry points in any form, such as "played FRAULEIN for 65". Nothing in the feed or on a profile carries their scores or counts.
- The player still sees all of their own statistics, with their rank as it would be on the board, and their own turns in the feed.
- Being seated at a table, and the moves the player makes there, stay visible to the table's players. That is part of playing. A table's players see who sits there, the events of the game and its own scores, and so does anyone else who may see the table: at a public table, anyone who watches it or reads its turns (`EVENTS`, whose `TURN` events hold them), and at a private table, the players invited there. A table's record of its own moves is not a statistic, so it keeps the player's moves and the program and machine they were made with.
- The server goes on counting the player's score, games and turns, so turning the option off shows all of it again. Deleting the account deletes it, as it does for every player.
- Nothing about the player's account changes. They still appear in the players online, which lists names and idle times only.

**Where each applies.** `invites.known` applies to every `INVITE` from any client, since the web, telnet, Play, `/invite`, the chat consoles and the services with their own invitation commands all invite with `INVITE`. `stats.hidden` applies to `TOP`, `PROFILE` and `FEED`, and so to every leaderboard, profile and activity list. Each client's own words for a decline are the same ones it uses for a player who said no.

## Invitation mail

A server can email a player when someone invites them to a table. The setting `invites.mail` turns it on for the server, and it is off unless an operator turns it on, so a server never starts mailing its players unasked. When it is on, each player can turn it off for their own account.

**Settings.** They go in the admin menus (Sign-in, Invitation mail, which is there while sign-up is by email), in the settings file, or in the environment as `PARLOR_` and the key in capitals with `_` for the dot, such as `PARLOR_INVITES_MAIL`. A value set in the admin menus wins over the settings file, and the settings file wins over the environment. Empty means the default.

| Setting | Default | What it is |
|---|---|---|
| `invites.mail` | `off` | `on` to mail players who are invited to a table. |
| `invites.mail_per_day` | 3 | The most invitation mails one player gets in 24 hours, from every inviter together. From 1 to 20. |
| `invites.mail_total_per_day` | 30 | The most invitation mails the whole server sends in 24 hours. From 1 to 1000. |
| `email.limit.total_per_day` | 100 | How many mails of every kind the relay allows in a day. Only invitation mail looks at it (Budget, below). Set it to what your relay allows. |

**The player's option.** It is called `mail.invites` and is on or off. An account that never chose has it on, and that default is written in one place, `OPTION_DEFAULT` in `parlord/invitemail.py`. The server keeps a row only for an account that chose the other way, and deleting the account deletes the row. `PROFILE` lists the option, and `PROFILE SET mail.invites on|off` changes it, only while `invites.mail` is on. While the server does not mail invitations, no client shows the option. Each client sets it as it sets the privacy options: the web's profile settings page has the checkbox "Email me when someone invites me to a table", `/privacy mail on` and `/privacy mail off` change it at any console that runs the shared commands, and ParlorNet Play can add a toggle with `PROFILE` (docs/modern-client.md).

**When a mail goes.** The core looks at each new invitation once, at the next sweep (the sweep runs every 10 seconds), and not inside the `INVITE` request, so `INVITE` stays as fast as it was. A mail goes only when all of these hold at that moment:

- The invitation is real and stored. An invitation that `invite_refusal` turns down for the invited player, because they ignore the inviter or accept invitations only from known players, sends nothing. The inviter's chat must not be muted by the operator.
- An invitation that was withdrawn, declined, expired or ended before the sweep sends nothing.
- The invited account has an email address, is not pending or suspended, and is not a bot.
- The invited player has not turned `mail.invites` off.
- The invited player is not online, which means signed in and active as Who is online says. A player who is online sees the invitation live.
- No cap below stops it.

A renewal of an invitation (`INVITE` again) is a new invitation, and the caps still apply to it. The invitations a server held when it started are not looked at, and neither are the ones made while `invites.mail` was off.

**Caps.** They exist so that nobody can use the server to flood an address. Each mail is counted in the mail log (below), so a restart does not reset them.

- A player gets at most `invites.mail_per_day` invitation mails in 24 hours, and at most one about the same inviter in 24 hours.
- The server sends at most `invites.mail_total_per_day` invitation mails in 24 hours.
- The mail never goes to an address on the server's blocked list, and none goes while the operator has paused sending.

**Budget.** Invitation mail counts in the server's mail log under its own kind, `invite`, and it uses none of the sign-up, recovery or alert budgets. The sign-up and recovery caps count mail by kind, so they never counted it. The per-address caps for sign-up mail count every kind, and they now leave invitation mail out, so an invitation cannot hold up the owner's own sign-up mail. The relay's limit is shared by every kind, and the operator names it in `email.limit.total_per_day`. Invitation mail may use only 60% of it: once the mail of all kinds in the last 24 hours reaches 60 mails of a budget of 100, no invitation mail goes until the count falls. Sign-up and password mail go on up to their own caps, so invitation mail is the first to stop when the day's mail runs low. Clearing the budgets in the admin menus (Status) starts the server-wide counts over for these checks too.

**At a cap.** The invitation still works. The invited player sees it when they sign in, and the inviter sees the normal answer to `INVITE`. Only the mail does not go, and nobody is told. The server's log gets a line that says which cap held it back, without a name or an address.

**The mail.** It is one fixed text in the core (`MailOut.invite_text` in `parlord/auth.py`), and nobody can add words of their own to it. The subject is `ParlorNet: NAME invited you to play GAME`. The body says that NAME invited you to a game of GAME on the ParlorNet server SERVER, where to sign in, that the invitation stays open for up to an hour, and how to turn these mails off. NAME is the inviter's name, which has only letters, digits, `-` and `_`, and at most 12 characters. The address is the server's web address from `web.public_url` when that is set, as the sign-in mail has it, and otherwise the server's name with the web port. It holds no table chat and no free text from the inviter, and it has no password or key. One recipient, in plain text. With the address `https://games.example.org/`, it reads:

```
Subject: ParlorNet: ann invited you to play Reversi

ann invited you to a game of Reversi on the ParlorNet server games.example.org.

To answer the invitation, sign in at https://games.example.org/. It stays open for up to an hour.

To stop these mails, open the profile settings page at https://games.example.org/profile.htm and clear the box about email, or type /privacy mail off at a console.
```

A server with no web address says "sign in to the server" and "on the profile settings page of the server's web site" instead.

## Account management interface

`parlord/accounts.py`, class `Accounts`: the only code that decides who a connection is. The core calls `greeting`, `begin` (SIGNIN, REGISTER), `answer` (ANSWER and the key of SIGNIN), `resume` (SESSION), `current` (every request), `sign_out` (SIGNOUT), `change` (PASSWORD), `key_issue`, `key_list` and `key_forget` (KEY); the admin calls `suspend`, `reset`, `delete`; `sweep` drops expired sessions, deletes pending accounts past their 24 hours and forgets temporary passwords past theirs. It keeps players and sessions in parlord's SQLite database.

## Admin panel

Blue-screen menus over telnet, in the manner of dialog and whiptail (a blue screen, gray dialog boxes with shadows, highlighted buttons; arrow keys, Tab, Enter and Esc), served by their own operator extension (`adapters/admin.py`) on the admin port, **6510**. They are 80x24, in the pc (CP437), utf8 and ASCII character sets with ANSI color. The menus are:

- **Server**: chat (what players may say: open, preset or off; Chat modes in docs/chat-commands.md), name (in the greeting and in the mail the server sends), message of the day (a small text editor; its placeholders, such as `{contribute}` for the contribute address, are filled in as deploy/README.md, A site of your own, describes), the contribute address (`site.contribute_url`, below), the docs address (`site.docs_url`: the docs site the web pages link to, for Docs and each protocol's key; the setting, else `PARLOR_DOCS_URL`, else http://docs.parlornet.org/; empty: the web links no docs, and the old documentation addresses answer Not found), default time per turn, and the names the web answers to (`web.hosts`; a redirect for any other Host goes to the first; empty: any; read when the container starts). It also sets the idle time after which a player no longer counts as online (`presence.idle`, described under "Who is online" above), and the most players signed in at once (`players.online_max`, below). The Export folder item sets `export.dir`, the private folder of the evidence exports (Saving evidence, below). While the site has no terms and privacy page, the Server and Status screens show the notice "No terms or privacy page is set up. This server keeps sign-up emails, the addresses of recent connections and, for dial-in, call details." It is only a notice, and it goes away once `pages/terms.htm` is loaded. The core's `Server.terms_page_missing()` says whether the page is missing.
- **Sign-in**: the sign-in method (`none`, `password`) and the sign-up method (`none`, `password`, `email`), each explained, the label, and Age and terms, a list of 0 (no age rule), 13, 16 and 18 for `signup.min_age` (The agreement step); for sign-up `email`, the SMTP relay (host, port, user, a password typed hidden and never shown, From), the caps below with their counters, the sign-up limits (below), the Invitation mail screen (Invitation mail, above), pause and resume sending, and a test email to an address the operator types.
- **Games**: which installed games and rulesets are offered (Offered: `GAMES` lists only those and `NEW` refuses the others; running tables play on), and the limits on tables and games (below).
- **Adapters**: which server extensions the container starts (web 6500, telnet 6502, IOS 6503, FIBS 6505, Outland 6506, DOoM 6507, GameMaster 6508, admin 6510, NetSprocket 6512, Play 6513, batnav 6514, Awale 6515, Networdz 6516, NetLuff 6517, ICDS 6518, Worthy Opponent 6519, RSCARDS 6520, dial-in 6521, and the bot, which has no port); a change takes effect when the container restarts.
- **Accounts**: search by name or address; suspend (ends every session) and unsuspend; mute and unmute (the player's chat is refused, below); reset (`password`: a temporary password shown to the operator to give the player, who signs in with it within 24 hours and chooses a new password, while the old password stops working at once; any method: the lockout is cleared, every session ends and every sign-in key is forgotten); delete (every session ends, and the player's profile, its counts, their recorded turns, their score, the programs and machines kept with their moves, and what the tables were told they played with are deleted too), and the name becomes `unknown` in saved text, which Names in saved text, below, describes). All of these go through the accounts component.
  - **Data request.** The Accounts screen's Data request item mails the player everything the server holds about the account, to the address on the account (Data requests, below). It shows that address and asks for one more address to put in blind copy, which may be empty. Then it asks before it sends.
  - **Saving evidence first.** Suspend and Delete offer to save a copy of the evidence before they act, and the offer starts as Yes. The screen says what the copy holds and where it went (Saving evidence, below).
  - **Reports keep the name.** The question that asks for the confirmation says that saved tables, events and chat lines show the name as `unknown` afterwards. It also says how many reports name the account, which keep the name for `reports.keep_days`. The message after the deletion says the same. The admin socket's `delete` reply has `reports_kept` and `keep_days` for this, and each account in the `accounts` reply has `reports`.
  - **Telling the player.** After the confirmation, the menus ask one more question when the account has an address: "Email NAME to say the account was deleted?" The answer starts as No, so the mail is opt-in. The admin socket's `delete` request takes the same choice as `notify`, `true` or `false`, and it is `false` when left out. The reply has `mail`, which is `sent`, `failed` or `none` (no mail was asked for, or the account has no address), and `mail_error` with the reason when it is `failed`. The server takes the address before the deletion removes it and sends the mail after the deletion is done. If the mail cannot be sent, the account stays deleted, and the menus say that the account was deleted but the email could not be sent. The server log gets one line, `admin: an admin deleted the account NAME; ...`, that says whether an email was sent. It never holds the address.
  - **What the mail says.** It is one fixed text in the core (`MailOut.deleted_text` in `parlord/auth.py`), and nobody can add words of their own to it. The subject is `ParlorNet: your account was deleted`. The body says that the account NAME on the ParlorNet server SERVER was deleted and that its profile, scores and game record were deleted as well. These are what `Accounts.delete` and the store remove with the account (its profile and saved settings, its scores, its played turns and play counts). The mail does not mention a running game that ends. It says to contact the operator of the server if the reader did not expect this, and it gives the address of the terms and privacy page when the server has one. It holds no password, key or other private data. It goes out at once, to the address the account had, and the server counts it in the mail log under its own kind, `deleted`. It uses none of the sign-up or recovery budgets. A blocked address gets no mail.
- **Tables**: list; end a table (a running game ends with `END abandoned`, an open table is removed).
- **Scores**: whether the leaderboard is shown (`scores.show`), the points for each result (below), and Reset scores, which after a confirmation sets every player's score back to nothing, at the start of a festival for example. The games stay recorded: their tables, events and turns, and the points each gave, including those of private tables. The admin socket's request is `reset_scores`.
- **Status**: uptime, connections, players, tables, email counters, the budgets (Clear budgets), and the sign-ups: the pending accounts as "n of max", how long each may wait (24 hours), and how many addresses are in their cooldown and for how long. Its Sign-ups button clears the cooldown of one address, typed by the operator (hashed for the lookup, never stored or logged), or of every address after a confirmation ("Clear address cooldowns"). The admin socket's requests are `signups`, `clear_cooldown` (with `address`) and `clear_cooldowns`.
- **Reports**: what players reported, newest first, with the chat lines kept as evidence, and the actions on each one (Handling reports, below).
- **Alerts**: the addresses that get mail when something needs a look and a summary once a day, which events are mailed at once and which wait for the summary, the summary's hour, the daily cap, and a test alert (docs/alerts.md).
- **Analytics**: whether analytics is on (`analytics.enabled`), how many days the built-in provider keeps events (`analytics.keep_days`), where the intake listens (`analytics.intake`), the loaded providers by name with the events each handled, dropped and failed on, the drops and errors, and Clear, which deletes every event the built-in provider holds (docs/analytics.md).

Settings live in the SQLite database and take effect at once; the command line (`--auth`, `--signup`) and the container's environment (`PARLOR_AUTH`, `PARLOR_SIGNUP`) only give defaults. A settings file (`--settings-file`) can supply secrets such as `email.smtp_password` without writing them to the database; a value set in the menus takes precedence. The limits above can go there too, as `games.active_max=30` and the like. `signup.min_age` (0, 13, 16 or 18) can too, and so can the environment's `PARLOR_SIGNUP_MIN_AGE`, which gives a default.

**Limits on players, tables and games.** Each is a whole number, set in the admin menus (Players online under Server, the rest under Games) or in the settings file; 0 or empty means the default.

| Setting | Default | Most | What it limits |
|---|---|---|---|
| `players.online_max` | 200 | 5000 | Players signed in at once, on every frontend together; a web session counts until it ends. Past it a sign-in is refused with `ERROR BUSY wait=60 the parlor is full (200 players). Try again later.`. A player signed in already may sign in again elsewhere, and bots neither count nor are refused. `WHO` lists as many players, and the bots. |
| `games.active_max` | 20 | 999 | Games one player is playing at once. At that many they cannot sit down at another table until one ends: `ERROR LIMIT you are playing 20 games, the most allowed here; finish one first`. Finished and resigned games do not count. |
| `games.waiting_per_type` | 2 | 99 | Open tables of one game type a player sits at, waiting for opponents: `ERROR LIMIT you are already waiting at 2 Reversi tables; start or leave one`. Other games count on their own, and taking the seat that starts a game is not waiting. |
| `games.tables_max` | 400 | 5000 | Tables on the server, finished ones (kept a day) included (`ERROR FULL`). Each takes up to about 100 KB of memory, so 400 stay near 40 MB, well within the container's share. |
| `games.open_hours` | 24 | 720 | Hours an open table stays while nobody joins it and nothing happens there. |
| `games.turn_max_days` | 5 | 30 | Days per turn a new table may set at most; `turn=` past it is `ERROR BADOPT` with the maximum. Running tables keep their own, and the default time per turn (Server) is held within it. |
| `chat.mode` | `open` | | What players may say: `open`, `preset` (only numbered phrases) or `off`. Also `PARLOR_CHAT_MODE`. Set under Server, Chat. docs/chat-commands.md, Chat modes. |
| `ignore.max` | 200 | 5000 | Players one player may ignore with `/ignore`. Past it, `/ignore` is refused (`ERROR LIMIT`) with a note on how to remove someone, and the operator gets the alert `ignore.limit`. The server reads each ignore list whenever a table's chat is read, so this keeps the lists to a size it handles easily. Set under Server. |
| `reports.keep_days` | 90 | 3650 | Days a report is kept before the server deletes it (Handling reports, below). Set under Server. |
| `lists.max` | 20 | 200 | Tables `LIST` lists besides the player's own tables and invitations, which are always all listed; a last line `MORE n` says how many more there are. |

**Time limits on the public port.** Each connection on the public port is in a class, and each class has three time limits (protocol.md, Time allowance). A call that a dial-in gateway carries is in the dial-in class, `dialin`, and every other connection is in the default class, `default`. A call that the dial-in extension takes to telnet is in the dial-in class too, with the same limits. The settings go in the settings file, or in the environment as `PARLOR_` and the key in capitals with `_` for the dot, such as `PARLOR_DIALIN_CALL_MINS`. The settings file takes precedence over the environment. Each limit is whole minutes from 0, which means no limit, up to 44640, a month. Empty means the default.

| Setting | Default | What it is |
|---|---|---|
| `dialin.gateways` | none | The dial-in gateways' addresses or networks, separated by commas. Only they may send a PROXY header (protocol.md, Dial-in gateways). Without it, no connection is a call. |
| `dialin.call_mins` | 75 | Minutes one call may last, counted from when the call came up. |
| `dialin.user_month_mins` | 60 | Minutes one player may be signed in on calls in a calendar month (UTC). |
| `dialin.pool_month_mins` | 150 | Minutes all calls together may last in a calendar month (UTC), signed in or not. |
| `default.call_mins`, `default.user_month_mins`, `default.pool_month_mins` | 0 | The same limits for every other connection on the public port. |

The server keeps the minutes used in the table `allowance`, by month, class and player, with the empty name for the pool. It keeps only this month's and last month's. Deleting an account deletes its rows, and the pool keeps its minutes.

**Scores.** Every finished game at a public table gives each player seated at it points (docs/protocol.md, Scores and the leaderboard), counted when the game ends with the values set then. A game at a private table gives none, unless a bot sits at the table. The server keeps the result in the record of the players' games, and the leaderboard, the ranks and the scores on profiles leave it out. Each value is a whole number from 0 to 99, set in the admin menus (Scores) or in the settings file; empty means the default.

| Setting | Default | What it is |
|---|---|---|
| `scores.win` | 4 | Points for a win; also for every other player still playing when one resigns or runs out of time. |
| `scores.draw` | 2 | Points for a draw, for each player sharing it (in a game of three or more, a tie for first). |
| `scores.loss` | 1 | Points for a game played to its end that someone else won. |
| `scores.resign` | 0 | Points for resigning, running out of time, or leaving a game of three or more. |
| `scores.show` | `on` | `off` hides the leaderboard and the scores on profiles on every frontend (`TOP` answers `ERROR NOSCORES`); games are still scored. |

There is no protection against cheating, by design: on a public server any score is easy to get, so the leaderboard is meant for conferences, festivals and LAN parties, where the operator can reset it when the event starts. A public server may prefer to turn it off.

The two player limits on games are checked when a player sits down (`JOIN`, taking up an invitation, and `NEW`) and exempt bots. A game that starts is never refused or ended for them, so a player whose waiting tables fill up can be playing more than `games.active_max`, by at most those tables.

**Setting up your site.** When you set up a server, give it its own words and pages. Each item is a file in the site directory (deploy/README.md, A site of your own, has the formats), and none is required. The admin menus do not edit these files, apart from the message of the day.

- `motd.txt` is the message of the day. It says what the server is and how to reach it. Without it, the server shows the image's message of the day until you save one in the Server menu.
- `welcome.htm` is the insert after the message of the day on the welcome page. Without it, the welcome page shows only the message of the day.
- `pages/NAME.htm` is an extra page at `/NAME.htm`, such as how to dial in. Without such files, the site has no extra pages.
- `pages/terms.htm` is your terms of use and privacy statement, as one page. ParlorNet ships no text for it, and What this server records, below, lists the facts to start from. While the page is missing, the Status and Server screens show a notice and the web pages and Play carry no link to it. While it exists, every new account is asked to agree to it (The agreement step), and you can add an age with `signup.min_age`.
- `signup.min_age` is the age a new player confirms, 13, 16 or 18. It is a setting and not a file: set it in the admin menus (Sign-in, then Age and terms), in the settings file or with `PARLOR_SIGNUP_MIN_AGE`. At 0, the default, sign-up asks about no age. With a terms page, the question covers the page too. Without either, sign-up asks nothing.
- `rules/GAME/ID.json` is an extra ruleset for a game. Without such files, only the standard rules every release has are offered.
- The placeholders, such as `{name}`, `{web}` and `{port:TELNET}`, put the server's own name, addresses and ports into these files. Without them, you type those into the files and change them when they change.

**The message of the day** is plain ASCII, with no limit on its lines except the file's size (32 KB); a client that asks for pages (`PAGE`) gets a long one in pages, and a client that does not gets it whole. A line of up to 73 characters is shown as written on every frontend (the web shows it in `<pre>`, telnet before the login prompt, the protocol's `GET motd`), so it can hold an ASCII layout. The image's is `deploy/motd.txt`, an ASCII box 39 columns wide (a 40-column screen shows it whole, without wrapping onto blank lines) that names no address, and last two lines that say it is a server setting, the file's path and when it last changed (plain text: an operator who writes their own message drops them). A server's own message goes in `motd.txt` in its site directory (deploy/README.md, A site of your own), which comes before the image's. The web shows it in an ivory box under a light green "Message of the Day" header. It is given with `--motd` (the site directory's `motd.txt`, else `PARLOR_MOTD_FILE`) until the menus set one. Its placeholders are filled in from the server's configuration, such as `{host}` and `{port:TELNET}`. Where it says `{contribute}`, the contribute address goes: the setting `site.contribute_url` from the menus (Server, Contribute) or the settings file, else the environment's `PARLOR_CONTRIBUTE_URL`, else the project's home, https://github.com/eric-cgn/parlornet, where anyone can get the source to run a server or contribute. Set to nothing in any of those places, it is cleared, and every line holding `{contribute}` is left out, as is every line holding another placeholder with no value, so no such placeholder ever shows.

**Two sockets.** The menus have no power of their own. They talk to parlord's admin socket (127.0.0.1:6599, JSON lines, `parlord/admin.py`), which speaks TLS 1.3 with a pre-shared key like the extension channel but accepts only keys enrolled with the admin role (`python -m parlord.frontends --keys DIR add admin --role admin`; the container's start script does this), so no player-facing server extension can make admin requests. The admin port, 6510, is what the operator reaches: publish it on the host's 127.0.0.1 only (`ssh -L 6510:127.0.0.1:6510`, then `telnet 127.0.0.1 6510`). Since operators publish ports as they like, the menus also ask for the admin password.

**First launch.** While no admin password is set, parlord makes a one-time setup password at each start and prints it in its log (`docker logs`) with how to reach the admin port. Signing in with it allows only setting the permanent admin password (at least 8 characters), which is stored as a salted scrypt hash. Wrong admin passwords lock the admin sign-in on the players' schedule for the client address they come from (the admin adapter passes it), so a guesser at one address cannot keep the operator out from another; the counts are kept in memory. A forgotten password is cleared with `python -m parlord.admin --db /data/parlord.db --reset-password`; the next start prints a new setup password.

## Handling reports

A player tells the operator about another player, or about anything else, with `/report [NAME] [TEXT]` at a table (docs/chat-commands.md), with `REPORT` from a program (docs/protocol.md, Reports) or, as a last resort, with the form at `/report.htm`, which the footer of every web page links to unless the operator set `web.report_link` (`PARLOR_WEB_REPORT_LINK`) to `off`. The form has a checkbox, "This may be illegal". `/report` and the other clients have no such box, except a program that sends the fourth field of `REPORT`. **A report is invisible to the other players.** No event, view, list or turn record shows it, and the player reported is never told. The reporter gets one private line, "Your report was sent."

**What the server keeps.** Each report is a row of the `reports` table: its number, the time, the reporter (or the address of someone who sent the form without signing in), the player reported if the report named one, the table and its game, the reason, the last 30 chat lines of the table with who said each and when, whether the reporter marked it as possibly illegal, and a status. The chat is taken when the report is made, so it is there even after the table is gone. A report sent away from a table uses the table the reporter was at last. The server deletes a report after `reports.keep_days` days (90 by default, set under Server in the admin menus or in the settings file), and the sweep that does it runs about once an hour. Deleting a player's account does not delete or change a report that names them, as the reporter or as the player reported, so the operator can still act on what was said. The report keeps the name, the reason, the chat lines and the copy of the table's events as they were (Names in saved text, below).

**The report reaches you at once.** Each report is mailed as a mail of its own to the addresses in `alerts.to`, as the alert `abuse.report` (docs/alerts.md). The mail says who reported whom, where, when and why, shows the chat lines, and names the way to act on it. When the reporter marked the report as possibly illegal, the subject ends with "(may be illegal)" and the text says so. There is no hold of an hour for a problem, as other alerts have. Report mail has its own daily cap, `alerts.max_reports_per_day` (50 by default), apart from `alerts.max_per_day`. A report the cap holds back is still kept, and the daily summary lists it. A signed-in player may send 10 reports an hour. The form is limited to five an hour for each address of a visitor who is not signed in, and to 100 a day for all such visitors together. Past a limit the report is refused with `ERROR LIMIT`.

**The Reports screen.** The admin menus list the latest 50 reports. A new report that its reporter marked as possibly illegal comes first, with ILLEGAL? at the start of its line, and the rest follow, newest first. A marked report that was acted on or dismissed goes back to its place by date, and its screen still says that it was marked. Choose one to read it and its chat lines, then Actions:

| Action | What it does |
|---|---|
| Mute, Unmute | turns the reported player's chat off or on again (below) |
| Suspend, Unsuspend | the account's own suspend (Account management): every session ends and the player cannot sign in. Suspend offers to save the evidence first (Saving evidence, below) |
| Dismiss | marks the report dismissed and keeps it until `reports.keep_days` runs out |
| Delete | removes the report and its chat lines at once. It offers to save the evidence first |

Mute and Suspend mark the report as acted on. Mute and Unmute are also in the Accounts screen.

**Mute.** A muted player stays signed in and plays on, and everything else works. A chat line from them, at any table, is refused with `ERROR MUTED Your chat is turned off.`, and nobody sees it. It covers the chat through the core (`CHAT`, `/say` and every chat box that sends them), and the chat boxes and tells that a server extension carries itself, which ask the core first (`CHAT -`, docs/chat-commands.md, Chat modes). The flag is kept with the account.

**Ignoring.** A player may ignore as many players as they like with `/ignore NAME`, up to `ignore.max` (200 by default). Their chat and invitations no longer reach the one who ignores, and nobody else sees a difference. The list is kept with the account and is deleted with it, and with the account of anyone on it, so a name that is taken later starts clean. A player who hits the limit gets a plain refusal and the operator gets the alert `ignore.limit`, at most once an hour for each account. The server never suspends or mutes anyone for hitting it.

## Saving evidence

Suspending a player ends their sessions. Deleting an account removes what the server holds about it, and deleting a report removes its chat lines. Before any of these, the admin menus offer to save a copy of the evidence. The offer starts as Yes, and the screen says what was saved and where. The same action is the admin socket's `export` request, with either `report` (a report's number) or `name` (an account). It asks for exactly one of them.

**What the copy holds.** The copy is one JSON file. Its `manifest` says what the file is, when it was made (UTC), which server made it, how many reports, tables, chat lines and accounts it holds, and what it leaves out. The rest of the file has three parts.

- The `reports` part holds the report, or every report about the account. Each one has its time, who reported, who was reported, the table, the reason, whether the reporter marked it as possibly illegal (`marked_as_possibly_illegal`) and the chat lines the server kept with it.
- The `tables` part holds each table the reports name, and for an account saved by its name, the tables where the account sits now. Each table has its game, its seats while it exists, its events and its chat lines with who said each. A report keeps its own copy of a table's events, so the events are here after the table is gone. While the table exists, its own events replace that copy.
- The `accounts` part holds the connection records of the accounts involved, which are the player reported, the reporter and, for an account saved by its name, that account. Each account has its dates, whether it is suspended or muted, whether it has a verified address, its sessions (the extension, the method and the times), its sign-in keys (the extension, the label and the times), the client addresses it signed in from lately, the lines about it in the mail log (the kind, the time and the address that asked for the mail), and its dial-in minutes. An account that was deleted since is listed with what the server still holds under its name.

The file leaves out passwords, temporary passwords, session ids, the secrets of sign-in keys, email addresses and the stored game states of the tables. It also leaves out the analytics extension's own database, which keeps client addresses in a file of its own.

**Where it goes.** The folder is the setting `export.dir`, which the Server menu shows as Export folder. When the setting is empty, the folder is `exports` in the data folder, beside the database (`/data/exports` in the container). The server makes the folder with mode 0700 and sets that mode each time it saves. Each file has mode 0600. The folder is outside every directory that a server extension serves, as long as the setting does not point into one. The settings file can set it as well. A file is named with the date and the report or account, as `2026-12-02-report-17.json` or `2026-12-02-account-bob.json`. A second export on the same day gets `-2`, `-3` and so on after the name.

**What the server does not do.** It never deletes an export. The folder holds chat and client addresses for as long as the operator keeps the files, so treat it like the database and its backups (What this server records, below). The log gets one line for each export, with the file's name and nothing of the content.

## Data requests

A player may ask the operator for the data the server holds about their account. The terms page says that a player asks by mail from the address of the account. The operator then makes the data with the Data request item on the Accounts screen. The admin socket's request is `data_request` (`parlord/datarequest.py` makes the data).

**Who asks.** The server mails the data only to the address on the account. The admin cannot type another destination, and a `to` in the request is ignored. So a request from someone else gets the data to the account's holder and to nobody else. The operator should still check that a request comes from the account holder before acting on it. The sender's address must be the address that the Accounts screen shows for the account. A sender's address in a mail is easy to fake, so when there is any doubt, reply to the address on the account and ask the holder to confirm. An account with no address cannot be checked this way, and the operator needs another way to be sure who is asking.

**What the mail holds.** The mail holds the account (name, email address, when it was made and last used, and the agreement record: when the player agreed and the hash of the terms text), the profile and the settings that server extensions keep, the privacy options, the scores and statistics, the results of the games played (each marked as counted on the leaderboard or not, which a game at a private table is not), the tables where the player sits now with their seats, the turns the server still keeps, the chat lines the player said at tables that still exist, the players met, the ignore list, the reports the player filed, the invitations that wait, the mail the server sent (its time and kind), and the connection records (sessions, sign-in keys by number and label, the client addresses the player signed in from lately, and dial-in minutes).

**What it leaves out.** The other players' email addresses and client addresses, and what other players said, are not the requester's data and stay out. So do the scrambled password, a temporary password, session ids, the secrets of sign-in keys and the token of a Play notification subscription. The client address that asked for a mail, in the mail log, is left out too, since a stranger may have asked. The mail lists the reports about the account only as a number, "N reports exist", and gives no text and no status. Giving out what players said in a report, or what the operator did about it, would harm how the operator handles abuse, and the player's own record of what they filed is complete without it. The mail also says that the analytics extension and the Play extension keep files of their own, which the core cannot read.

**In the body or as a file.** Up to 20,000 characters, the data is plain text in the body, in titled sections. A longer record goes as one attached file, `parlornet-data-NAME-DATE.json`, with a short body that says so. The file is plain text in JSON format. A record that is larger than 8 MB is not mailed. The action says so and offers the private folder instead.

**The mail facility's limits.** The mail passes through the same facility as every other mail. Nothing goes while sending is paused, or to an address on the blocked list. A data request has caps of its own and uses none of the sign-up or recovery budgets. One address gets two a day. The server sends 20 a day. All mail together stays within `email.limit.total_per_day`. The mail log keeps one line, as for any mail: a keyed hash of the address, the account's name, the time, the kind `datarequest` and the client address that asked for it, which is the admin console's. The line goes after 3 days like the others. It does not count against an address's own sign-up or recovery mail.

**The extra address.** The admin may type one more address, for example the operator's own. It gets a blind copy, so the player's mail does not name it. It is checked like an address in a settings field, it is refused when it is on the blocked list, and the server keeps it nowhere. It is not in the mail log, in the database or in the server's log. It means that the operator reads everything in the mail, so use it only when the operator needs to keep a record.

**The confirmation.** The action first shows where the mail goes and how big it is. After the extra address is typed, it shows both addresses and the number of reports about the account, and asks before it sends. Without `confirm: true` the socket's request only returns that preview and sends nothing.

**No verified address.** An account that signed up by name or by password has no address, and an address that its owner never used to sign in is not verified. The action says so and offers to write the same data to the private folder of the evidence exports (Saving evidence, above) as `DATE-data-NAME.json`, with mode 0600. The operator then passes it on in a way the operator trusts, and deletes the file afterward, since the server never does.

**The log.** The server's log gets one line for each data request, which says that one was made for the account and whether the mail was sent, could not be sent or was written to the folder. It holds no address and none of the data.

## What other players see of a suspended or a deleted account

**A suspended account.** The account still exists, so players see what they saw before, with one exception. The name stays in the player list of a table where the player sat, in the saved events and chat lines, on the leaderboard and in the activity feed, and `PROFILE NAME` still answers. The profile no longer shows the machine the player typed ("the machine I play on", up to 40 characters), so it has no `PREFERRED` line while the account is suspended. The text is kept, and the profile shows it again when the account is unsuspended. The counts, the score and the machines and programs counted from the player's turns stay on the profile as they were, since the server counted them and the player did not type them.

**A deleted account.** The profile is deleted with the account, so `PROFILE` for the name answers `ERROR NOPLAYER`, and the machine text is deleted from the database. In the saved events, chat lines, seat lists and invitations the name is `unknown` (Names in saved text, below). The words of a chat line that the player wrote stay in the table's saved chat, with `unknown` as the speaker. Reports that name the account keep the name until `reports.keep_days` ends them.

## Names in saved text

While an account exists, its name stays in every text the server saves. The seat lists of tables, the events, the chat lines, the invitations and the daily records name the players, so a saved text stays readable and a person can see who did what. When an admin deletes the account, the server replaces its name with `unknown` in that text. A player who takes the name later is then not taken for the old one. `unknown` is a reserved word, so nobody signs up under it.

**One transaction.** The deletion of the account and the replacement in the database are one transaction. When it fails, the account stays as it was. The tables the server holds in memory get the same replacement right afterward, before anything is saved again. An account that nobody ever signed into (a pending sign-up) sat at no table and wrote no line, so its deletion changes no text.

**What changes.**

- The seat list of every table, finished tables included. The owner of a table is cleared, which is what the deletion has always done.
- The events of every table. A `JOIN`, `INVITE` or `UNINVITE` event holds the name in a field of its own, and that field becomes `unknown` when it is the name, in any case, since one account has one name. A chat line is free text. In a chat line the server replaces only a whole word that is the name exactly as it was stored, capitals included, so `bob` in "thanks bob." and "bob's turn" is replaced, while `bobby`, `bob-2` and `Bob` are not. A letter, a digit, `-` or `_` next to the name makes it part of a longer word. The speaker that the table keeps with each chat line becomes `unknown` too.
- The invitations. Those made to the account are withdrawn, and the event that says so names `unknown`. Those the account made show `unknown` as the inviter.
- The mail log's name and inviter, which the log keeps for 3 days. The line for the mail that tells the address the account was deleted has `unknown` as its name.
- The alerts' daily records: the new players, the players seen, the sentences that wait for the summary or for the next alert mail, and the keys that tell one problem from another.
- The analytics events. The core changes the queued ones and tells the analytics extension, which changes the built-in database (docs/analytics.md). Providers the operator adds are not told.
- The notices that wait for server extensions.
- The files of the server extensions. The core tells each extension that keeps a player's name on disk, and the extension deletes what it holds under the name. The analytics extension replaces it in its database (above). The Play extension deletes every push subscription kept under the name, in `push.db`. No other extension keeps a name on disk (docs/protocol.md, Deleted accounts).

The turns of the account, its scores and its record of the players it met were deleted with it already, so the saved text of the games has no other line of its own.

**What does not change.**

- **The reports.** A report is the operator's record for handling abuse, and the server deletes it after `reports.keep_days` (90 days by default). A report keeps the names of the reporter and of the player reported, the reason, the chat lines kept with it, the copy of the table's events and the sentence of the report's alert. The reason is that a report must still say who did what while the operator acts on it. The admin menus say so before the deletion and after it, with the number of reports that name the account.
- **The evidence files** that Saving evidence wrote, which are kept until the operator deletes them.
- **Backups** of the database and of the data folder, for as long as the operator keeps them.
- **The log** of the container, which does not hold what players say but may hold a name in some lines.
- **Table data** that server extensions keep with a table (`TABLEDATA`). Those hold marks that the extensions write and no name today.
- **Push subscriptions the Play extension did not hear about.** The core tells the extension when it deletes an account (above), and the core holds the name until the extension asks. When the core restarts first, or when push is off, the extension does not hear. Its rows for the deleted account then stay in `push.db` until a new account of that name turns notifications on, which deletes them, or until the operator deletes `push.db`. They are never used in the meantime (docs/play-notifications.md, What happens when an account is deleted).

## Email

**Transport.** Mail goes by plain SMTP only, with a host, a port, a user and password that can only send, and a From address (settings `email.smtp_host`, `email.smtp_port`, `email.smtp_user`, `email.smtp_password`, `email.from`). The connection is always encrypted and the relay's certificate is always verified against the system's CA certificates, for the host name in `email.smtp_host` (so set the relay's name, not its address): STARTTLS on any port but 465, implicit TLS on 465 (or with `email.smtp_tls=tls`). A relay that offers no STARTTLS, or whose certificate does not verify, gets nothing, neither the credentials nor the mail; the step is refused with `ERROR NOMAIL`. For a relay with a certificate from a CA of your own, name that CA's certificate file in `email.smtp_ca_file` (settings file). Any provider that offers SMTP works; the release includes no provider's API, SDK or credentials. Until a relay is set the transport is `log`: nothing is sent, and the log gets the address and subject only, never the body.

**Temporary passwords.** A mailed password is a temporary password (Passwords and temporary passwords, above): about 59 random bits, good for 24 hours, and stored only as an scrypt hash. Each wrong one counts toward the name's lockout like any wrong password.

**Sign-up limits.** Two settings (admin menus, Sign-in, Sign-up limits; or the settings file):

| Setting | Default | What |
|---|---|---|
| `signup.address_cooldown` | 7 days (604800 seconds) | After a sign-up email to an address (the temporary password, or the notice to an address that already has a name), no other sign-up email goes to it for this long. |
| `signup.max_pending` | 60 | Pending accounts (made by sign-up email and not yet signed into) at once. |

- **One email per address.** Addresses are compared in lower case without surrounding spaces, as everywhere. A sign-up that gives an address in its cooldown is answered exactly like one whose mail went: the same lines, the same caps and counts (it is counted as a mail), about the same time, and it makes a pending account in the same way; but nothing is sent, and nothing signs in to that account. The lines after the address say so for everyone: "If you haven't received the email, it may take a while; you can ask again after 7 days." The cooldown starts when a mail goes and is not lengthened by later requests; a pending account's end does not lift it. Only the operator can (Status, Sign-ups). The database keeps no address for this, only a keyed hash (below).
- **At most so many waiting.** A pending account takes a place when its address step is done and holds it, with its name, until someone signs into it or its 24 hours end. While every place is taken, a new sign-up is refused before anything is asked: `ERROR BUSY wait=N Too many sign-ups in progress; try again in ...` (the wait is until the oldest place frees). The web, telnet, FIBS and IOS show that text; the core's sweep deletes pending accounts as their time ends, which frees their places and their names. Another sign-up for a pending account's name is `ERROR NAMEINUSE`.
- **Recovery** (`reset` at the sign-in question) mails the address on file under its own caps below, and neither the cooldown nor the places apply to it. A pending account has no recovery: its mailed password is the only way in.

**Caps.** parlord counts a send before it is made, in sliding windows kept in SQLite (so restarts do not reset them). Each default below is a setting (`email.limit.<key>`) the admin menus can change up to a ceiling:

| Per | Default |
|---|---|
| address | 3 an hour, 6 a day, at least 60 seconds apart; recovery mail to an address on file counts only recovery mail to it, so sign-ups naming that address cannot use up its owner's recovery |
| name | 2 an hour (not for recovery), 4 a day; recovery from an address the player signed in from is not counted here (it has its own 2 a day) |
| name, asked from one client address | 2 recovery mails a day |
| connection | 2; after that the player must reconnect |
| client address (the public port's peer; the address a server extension passes with `SOURCE`) | 4 an hour, 10 a day, sign-up and recovery together; and no more sign-up mail for the day once 2 addresses mailed for it bounced |
| sign-up, whole server | 3 a minute, 20 an hour, 60 a day; 30 a day to addresses never verified before |
| recovery asked by strangers, whole server | 3 a minute, 20 an hour, 60 a day: a budget of its own, so a flood of sign-ups cannot use it up |
| owners' own recovery, whole server | 20 an hour, 60 a day: asked from an address the player signed in from, or finished by signing in with the mailed password; strangers' requests never count here |
| invitation mail | its own caps and a share of the relay's daily budget (`email.limit.total_per_day`, 100 by default); see Invitation mail. It is left out of the per-address counts above |

The cap for new addresses bounds how many bounces a flood of made-up addresses can cause, while returning players keep signing in. Set the server-wide caps (sign-up and recovery together) under your relay's own limits. Separately, one client address may start at most 20 sign-ups in 10 minutes (any sign-up method).

**When a cap is hit**, the step is refused with `ERROR BUSY` or `ERROR PAUSED` and a message that says which limit and when to try again (`wait=N`). Nothing is queued or sent later.

**Addresses in the mail tables.** The mail log (`email_log`, kept 3 days), the blocked addresses (`email_blocked`) and the cooldown (`signup_cooldown`) hold an address only as HMAC-SHA256 under a random key of the database's own, so the database keeps no list of addresses that never became accounts; an account's own address is on its player row. A pending account keeps its address there only if its temporary password was mailed to it, and only until it is deleted.

**Never send again** to an address in parlord's `email_blocked` table. It is filled by permanent failures at submission (SMTP 5xx for that recipient) and from a plain file named by the setting `email.blocked_file` (one address a line, `#` for comments), read when it changes. The public release only reads the file; filling it from a provider's bounce and complaint list is the operator's own, separate service. Bounces are counted by who asked for the mail: the client address that asked for the latest mail to a blocked address, or the address itself when that is not known. One client address whose sign-ups bounce is refused sign-up mail for the day (above). If bounces come from more than 3 such requesters in 24 hours, parlord holds sign-up mail until the operator resumes sending in the admin menus; recovery mail to addresses on file is never held.

**Message content** is fixed. A sign-up's mail gives the server name, the account's name and its temporary password, where to sign in (the web and telnet addresses the server speaks at the time, under its name), that the password works for 24 hours and that the first sign-in asks for a password of the player's own, and ends: "Nothing is kept until you sign in with this password. If you did not sign up for an account, you can ignore this message and it will expire shortly." A forgotten password's mail gives the same, says the old password keeps working until then, and that nothing changes if the reader did not ask. Of what the requester typed, a message holds only the name (at most 12 letters, digits, `-` and `_`) and the address it goes to, so the sign-up form cannot be used to send someone a message. One recipient per message, in plain text. The notice that an admin deleted an account (Admin panel, Accounts) is fixed in the same way. The data request mail (Data requests, above) is fixed around the player's own data, with one sentence before it and one after it. It gives the account's name, the server's name and the terms page's address, and nothing else. The invitation mail (Invitation mail, above) is fixed too, and it holds the inviter's name, the game, the server's name and the web address.

## What this server records

This section lists what a ParlorNet server keeps and for how long, to help you write your own terms and privacy statement for your players. Several facts depend on how you set the server up, and the last part names them. Check each one against your own server.

**Accounts and email.**

- An account is a name, a password hash (scrypt, with its salt), when it was made and last seen, whether it is suspended, a count of wrong answers with the time its lock ends, and, when the server asked the agreement question at sign-up, when the player agreed and a short hash of the terms page's text then. Names are kept in the clear. The account stays until a player or an operator deletes it. Deleting it removes its sessions, sign-in keys, saved settings, privacy options, the record of players it has met, profile, scores, played turns and time used. It also replaces the name by `unknown` in the saved text of tables, events, chat lines, invitations, the mail log and the daily records (Names in saved text), and it leaves the reports as they are.
- With sign-up by email, the account also holds the player's email address, in the clear, for as long as the account exists. An account that nobody signs into within 24 hours of its sign-up mail is deleted, and its address with it. With sign-up by password or by name alone, no address is asked for or kept.
- Each mail the server sends adds a line to the mail log with a keyed hash of the address, the account name, the time, the kind of mail and the client address that asked for it. The log keeps a line for 3 days. A mail that tells a player an admin deleted the account is one of them, with the kind `deleted`. An invitation mail has the kind `invite`, and its line also holds the name of the player who invited, because the server allows one such mail a day for each pair. That name goes into a mail to someone else, and it is kept like the other names in the log, for 3 days. The server does not keep the address itself after the deletion. A hash cannot be turned back into an address, but a copy of the database can test an address it is given.
- An address that the mail relay refuses is kept as a keyed hash with the reason and the time. That list has no end date.
- The sign-up cooldown keeps a keyed hash of each address that got a sign-up mail, for 7 days (`signup.address_cooldown`).

**Passwords, sessions and sign-in keys.**

- Passwords and temporary passwords are kept only as scrypt hashes. A temporary password stops working after 24 hours. The server never logs a password.
- A session is kept as the SHA-256 of its id, with the player, the server extension it belongs to and its times. It ends after at most 24 hours (`session.max_secs`) or after 2 hours without use (`session.idle_secs`).
- A sign-in key, which a player asks for with Stay signed in, is kept as a SHA-256 hash with the player, the server extension, a label such as the program's name, and when it was made and last used. It is forgotten after 90 days unused (`keys.idle_secs`), when the player signs out there, when the password changes and when the account is deleted. The player's browser keeps the key in a cookie (`pnkey` on the web pages, `pnplaykey` in Play).

**Tables, turns and scores.**

- A table holds its game state and its events, which include the lines players say at the table. An open table nobody touches goes after 24 hours (`games.open_hours`) and a finished table 24 hours after it ends. A table's invitations and data go with it.
- Every turn played at any table adds a row with the table, the time, the game, the player's name, the program and machine the player said they used, and the turn in words. The server keeps the latest 5000 turns. The profile counts of games, programs and machines go on after a turn is forgotten.
- Scores (points, wins, draws, losses and resignations, and the points each game gave) stay until the operator resets the scores or deletes the account. A player's profile holds the preferred machine the player typed. The option `mail.invites` is kept only when the player chose the opposite of what a new account has, and the choice goes when the account does. Each server extension may keep a few small settings with the account, such as colors, which go when the account does.
- A player's three privacy options (Privacy options, above) are kept with the account when the player turns one on, and go with it. A player who hides their statistics still has their score, games and turns recorded as before, and the option decides who is shown them.
- Each account keeps the names of up to 200 players it has shared a table with, and when they last did, so that a player who asks for it can accept invitations only from players they have met. A pair of players is in both records. Deleting an account deletes its record and removes its name from every other record.

**What the server keeps for abuse limits.**

- A client address that signed in as a name is trusted for that name for 30 days. The table `trusted` holds the name and the address (an IPv6 address as its /48) for that time. Deleting the account removes its lines.
- The counts that limit wrong answers, sign-ups, mail and connections per client address and for the whole server are kept in memory and are gone when the server restarts. The server uses the client addresses that the server extensions pass on.
- The admin menus' wrong passwords are counted per client address, in memory.
- The mail log's client address (above) is the client address the sign-up or recovery came from.

**Blocked words.**

- The refused names are not kept. The daily summary keeps a count of the refusals of the day by kind, in the database with the other counts of the day (docs/alerts.md), and never the text. The list itself is the operator's file in the site directory (Blocked words, above).

**Analytics.**

- The analytics extension's built-in provider keeps one row for each event: its name, its time, the player's name where it has one, the client address and a few properties. The events are sign-ins and failed sign-ins (with the method, whether the name has an account and why it failed, never the password), connections opened and connections that failed their opening, requests that a per-address limit refused, web pages served (the path without its query, the status and whether a known crawler asked), tables started (with whether a bot sat at them and whether the table is public), every turn played (with the game, the number of seats and whether a bot made it), games finished (with how many turns they took, how they came out, their length in minutes and whether a bot sat at them), a `presence` sample every 5 minutes (how many players are signed in, how many tables are in play, and the count through each way in), sign-ups refused (with the reason, age, terms, taken or limit), reports filed, and dial-in calls started and ended (with their minutes, never the caller ID). A turn, a sign-in and a game's end carry the player's name as the event's actor, and the daily summary uses names only to count distinct players. No event has a name in a property, and none holds a password, key, session id, chat text, reason of a report or caller ID.
- It keeps client addresses, because abuse monitoring needs them. It keeps a row for `analytics.keep_days` days, 7 by default, from 1 to 90, and deletes it then. The admin menus' Analytics screen clears them all at once. Analytics is on unless the operator turns it off with `analytics.enabled`. The database is `analytics/analytics.db` in the data directory.
- The core holds events in memory for a moment before the extension takes them. A restart loses them.
- Providers the operator adds, and the intake for the operator's own tools, get these events as well. What they do with them is the operator's business (docs/analytics.md).

**Data requests.**

- A data request (Data requests, above) adds a line to the mail log with the kind `datarequest`, like any mail. When the account has no verified address, the data goes into a file in the export folder instead, which stays until the operator deletes it. A file holds the account's address, its scores, its turns and its chat lines.

**Saved evidence.**

- The admin menus' Saving evidence action (Saving evidence, above) copies reports, the events and chat lines of their tables and the connection records of the accounts involved into files in the folder `export.dir`, `exports` in the data folder by default. A file stays until the operator deletes it. It holds the player names, the chat lines and the client addresses that the server held when it was made, and it is not covered by `reports.keep_days`.

**Dial-in calls.**

- The caller ID, the number dialed, the modulation and the rate of a call stay with the connection in memory. The server never stores or logs them, and they are gone when the call ends.
- A call's source address counts for the per-address limits in memory, as any client address does.
- The server keeps the seconds of call time used, for each player and for the parlor's pool, by month. It forgets months older than the one before.

**What depends on your configuration.**

- The mail transport decides where mails go. With `smtp`, your relay receives each mail with its address and keeps whatever its own policy says. With `log`, which is the default when no relay is set, the server writes each mail's address and subject to its log.
- `invites.mail` decides whether the server mails players about invitations. When it is on, the name of the player who invited goes in a mail to the invited player, with the game and the server's name. Nothing the inviter typed goes in it. Your relay sees it as it sees any mail.
- The sign-up and sign-in methods decide what an account holds. Under `none` an account is a name and nothing more. Under `email` it holds an address.
- Play's notifications, when a player turns them on, make the Play extension keep the push service's address and the browser's two public keys in `push.db` in its data directory, with the account's name, until the player turns the notifications off or the account is deleted. The core tells the extension about a deletion, and the extension deletes the account's subscriptions (Names in saved text, above).
- The log of the container (`docker logs`) holds lines the programs print. They include wrong admin passwords with the client address, the names of the server extensions, counts of failed resumes, and, for the IOS and FIBS extensions, each command that a signed-in player types, though not what players say to each other. The host decides how long Docker keeps that log.
- The web pages set the cookie `pn` for a session and `pnkey` for Stay signed in, and Play sets `pnplay` and `pnplaykey`, on the player's computer. Play also keeps a few settings, a hash of the message of the day and the layout of each Rummy Tile table in the browser's local storage. docs/cookies.md lists every one of them.
- A reverse proxy, a firewall or a hosting provider in front of the server keeps its own logs, usually with every request's address. ParlorNet does not control them, and they are not in this list.
- The database is one file, and so are your backups of it. They keep everything above for as long as you keep them. The analytics database, `analytics/analytics.db`, is a second file, and a backup of the data directory keeps it too.

## The database

Players (with their password hashes, temporary password hashes and pending accounts), sessions, sign-in keys (their hashes), tables, games and settings live in one SQLite file, `/data/parlord.db` in the container. A database from before sign-up mailed passwords keeps accounts in another format and is not carried over. When the server starts and finds one, it renames it to `parlord.db.old-<date and time>` (with its `-wal` and `-shm` files) in the same directory, says so in its log, and starts a new, empty database: players, tables and games in progress start over, and the admin menus ask to be set up again with a new setup password. Settings from the environment and the settings file still apply. The old file is left for the operator to keep or delete.

**Operator controls.** The admin menus show the counters, can pause email sending and can change the caps. Every shipped server extension passes its client's address with `SOURCE` (docs/protocol.md); the public port uses the connection's own. IPv6 addresses are counted by their /48. The Status screen shows the server's wrong-answer and mail budgets, with an alarm when one is used up, and Clear budgets frees them without a restart (each name's lockout and caps stay); it also shows the sign-up limits and clears address cooldowns (Sign-up limits, above).
