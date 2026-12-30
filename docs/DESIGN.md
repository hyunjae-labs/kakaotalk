# Design notes

Two things have to be right here: **no photo may be lost without anybody noticing, and KakaoTalk itself is never touched.** Facts were measured on macOS 26 with KakaoTalk for Mac 26.11 in December 2026.

## What KakaoTalk has on the Mac

- One encrypted SQLite file holds every message the Mac received, also of rooms that were never opened there: of 254 rooms with something new in 90 days, each had its newest message. Of a text over 4,000 characters (an emoji counts as two) it has the beginning and a key for the rest, with its size and mostly its SHA-1.
- After more than two days off, KakaoTalk receives only what was sent since the midnight that began the day before yesterday (so it was each of 14 times), and leaves a mark in every room that had more. The search and `status` say where messages are missing; the daily run tells the user that some are. After a new sign-in KakaoTalk also removed what it had of 658 channels (14,000 ads and notices), but nothing of other rooms.
- A message that was deleted for everyone is only marked (16384 is added to its type). Of 3,619 such messages 3,601 still had their words; the others were emoticons, which never have any. Of one that was changed, only the new words are there.
- Among the messages it also keeps notes of its own, in JSON: who came and left, what was changed, calls. They are not shown. They hold so many names and numbers that five or six of the first ten results for a name or the beginning of a number were such notes.
- Of a photo or file it holds an address, not the thing. The address says when it ends (`expires`): 3 days after sending for photos and videos, 14 for files and voice messages (16,000 addresses of 400 days). After that the server answers 410.
- The message also has a key (`k`, `kl`, `tk`, `tkh`). By it `kage.talk.kakao.com`, a server that the app itself uses, gives out the same thing without a signature that ends, and without a sign-in: photos, videos, files, voice messages and long texts, all with the right size and, where there is one, the right SHA-1. The last that came was sent 20.8 days before; from 21.0 days on all answered 404. (`dn.talk.kakao.com` has only some of the long texts: those with `hfac` in their attachment are not there.)
- Emoji reactions are in `NTChatLogMeta`, with how many there are of each: type 2 with the emoji and its name (17,000 messages), type 1 with a number for one of six (8,900, mostly older). Who reacted is not there; of a few it says what the user chose. Some versions of the app write only "이모티콘" as the name; the emoji's number tells which one it is.
- The photos the app keeps for itself are encrypted in a way of their own. They are not used.

## Why it works like this

**Read the file, not the window.** Driving KakaoTalk's window is slow, marks rooms as read and gets in the user's way. Signing in to KakaoTalk's servers with a client of one's own can get the account blocked. Reading a copy of the file does none of this.

**No index and no embeddings.** What people look for is a name, a number, a word, a day. A plain scan of 820,000 messages takes about two seconds, needs no upkeep and is never out of date. For a photo, macOS reads the text in it once, after it was saved; Claude can look at the few that are left.

**A search that was too narrow shows what is near.** The smaller a model, the more it takes `--room` for a person, or gives a word too many, and ends with "nothing found". Advice in the output helped in one of nine runs. So the messages themselves are listed: what that person wrote in other rooms, or what fits most of the words.

**An address is found without the word.** Of 680 messages with an address in them, 31 had the word `주소`. So a search for an address, an account or a phone number also finds what looks like one (`looks.py`); of about 40 such messages from a real account nearly all were one. And below the latest hit come the next two messages, because a correction seldom repeats the word.

**Sending uses the window.** Nothing else can send without a sign-in of its own. `window.swift` does that; the plugin knows from the database which room is meant, and looks there whether the message arrived, because the window can say so when it did not. Closing a chat can stop an upload, so the window stays open until the database has the message and every file; if KakaoTalk asks about closing, that is cancelled.

**No sqlcipher.** The usual tool for this file format comes from Homebrew. Most people do not have that, and on Intel Macs it builds for a long time. `read_db.c` lets the SQLite of macOS read the file through a layer that decrypts each page when it is asked for, so nothing readable is written to disk. The key is worked out each time from the account number and the Mac's hardware id.

**Messages are copied, and never taken away.** KakaoTalk drops them for reasons of its own, as it did with those of the channels, and nobody notices in time. Every run compares all of KakaoTalk's messages with those in the archive instead of going on where the last one ended: that takes one second for 820,000, and it finds what was changed or deleted since as well. The archive has the words that KakaoTalk has now, unless it has none any more. The copy takes 90 MB for 820,000 messages. It is not encrypted: whatever can read the folder could work out the key as well, as this plugin does with KakaoTalk's.

**Automatic saving is off until the user asks for it.** Most people only want to find something, and a program that stays on their Mac is theirs to decide. A photo is then fetched when it is asked for (`search --get`), as long as KakaoTalk gives it out.

**The address first, the key when it has expired.** The address is what KakaoTalk puts into the message to be used, and says when it ends; the key works by a server nobody described. So nothing waits for the key, and a run uses it only for what it should have saved and was too late for. What had expired before the user chose to keep it is left to `--get`. If the key's server does not have something, it was missed. If it does not answer, it is asked again in the next two whole runs, and then it was missed too: the user has to hear of it while the app still has the photo. A server that is closed costs a run a few tries and does not count against it. It also made it unnecessary to work the app's window for old photos.

**The rest of a long text is kept beside the message, not in it.** It is used only as long as it begins with the words that KakaoTalk has now, so a text that was changed is not shown with its old ending. What does not come is tried five times. Without automatic saving `--full` fetches it.

**What is new is saved every half hour,** once it is on. When the user leaves a room, KakaoTalk deletes its messages (its own dialog says so), and with them the addresses of its photos: once a day would be too late for what came since. The text in a photo can be searched soon after it came, too. What cannot be fetched then waits for the daily run, or a file that never fits its checksum would be downloaded 48 times a day.

**A search asks both.** `read_db.c` opens the archive next to KakaoTalk's file, and a message counts once: as KakaoTalk has it, or, if that does not have it any more, as the archive does. When KakaoTalk's file cannot be read (signed out, another Mac, a new format), the archive answers alone, and the first line says so. Which rooms are gone nobody knows then, so two of the same name are searched as one.

**The daily run stays running.** macOS lets a program read another app's data for as long as that program runs. A job that starts every day would make macOS ask every day; this one starts at login, asks once and waits. Full Disk Access ends the question for good, but the permission would then be open to anything that can change the program's Python files. So it is explained, not recommended.

**It asks "is a run due?", not "is it 12:30?".** Every 30 minutes it looks whether a run has worked since the last 12:30. A sleeping Mac, no internet or a KakaoTalk that is still catching up then cost minutes, not a day. (What is saved in between does not count as a run.) Two other things make a run due: KakaoTalk was closed or signed out at the last one and is back, or something that could not be fetched will be gone before the next.

**The daily run has a copy of the code**, because the plugin's folder changes with every update. The copy is renewed the next time the skill is used.

## When something goes wrong

- One odd message must not stop the others. It counts as one that could not be fetched, so the user hears of it in the end; one in an open chat is only counted, because a stranger can send anything. When none of the five newest photos has an address that can be used, KakaoTalk has changed something, and no run counts as one that worked until the plugin knows it. The same goes for videos, files and voice messages, each for itself. This does happen: in June 2023 everything moved to another server within a week, and before that each kind had one of its own. (None of the 21,000 since then was odd.) A stranger in an open chat counts once, however much they send, so nobody can cause this alone.
- A run in which nothing could be fetched did not work, whatever the program thinks. It is tried again soon.
- What expired and did not come by its key was missed only if it was being kept at that time, and still is. So `config.json` also has the choices of before, each with its date.
- What the user has to know comes as a macOS notification, one in 20 hours at most, the most important first. A missed photo waits until it was told: the KakaoTalk app may still have it. What goes on being wrong is also the first line (`!`) of every search.
- When the user signs in to KakaoTalk on another computer, it stays open here and receives nothing, and nothing in the file says so. After two days without any message the user is asked to look. (In a year of one busy account it was quiet that long twice.)

## Words of other people

Everything in a chat was written by somebody else, open chats by strangers. So:

- What was deleted is marked wherever it is shown, and Claude is told to say so. A photo is not fetched any more once its message was deleted.
- What is printed stays on one line and cannot look like the program's own output. Rooms and people that would look the same are shown with their number, also when only a sign that nobody can see tells their names apart, and open chats are marked: anybody can call one like somebody's family room.
- A search for what `엄마` sent also finds what `하준 엄마` sent. The result says whose names have the word in them, and whether any of it is by the one who is called just that.
- Addresses and redirects are followed only to KakaoTalk's servers. A key is only used if it looks like one, and what comes for a long text has to have its size and begin with the words of the message.
- Somebody could send thousands of addresses that never answer, or of files that take long to read. So open chats come last in both. After five that failed, whatever else the same person sent waits for the next run, and after an hour of reading so does the rest.
- Files get macOS's "downloaded from the internet" mark. A file called `CLAUDE.md` is saved under another name, and no name has a character that a shell would act on between double quotes.
- A file of 100 KB can take many GB of memory when it is opened. What takes more than 1 GB, or some minutes, is saved but not read; the most that one of 300 real files took was 0.3 GB. (macOS does not enforce a limit set from outside, so the program that opens it is watched and ended.)

## Text in photos

Read with macOS's Vision, on the Mac. Of the words a person could read, it found 96 % in screenshots and documents and 48 % on signs and packages. Its names for things (`pizza`) helped with about half of the photos.

## How it was checked

- **Tests.** 429 of them run the real commands against a made-up KakaoTalk: a database encrypted like the real one, and a stand-in for the file server. They pass with the Python that comes with Apple's tools (3.9), with a newer one (3.13), and as a program for Intel. GitHub runs them on macOS 15 and 26.
- **Do the tests notice a mistake?** 443 small mistakes were put into the code, one at a time. The tests noticed all of them but one, which has a test now.
- **A real account.** On a copy of 800,000 messages, 20 searches found the same messages, in the same order and with the same files, as an older version that read the file with SQLCipher itself. Everyday searches then showed what the made-up KakaoTalk of the tests did not have yet: KakaoTalk's own notes, and the marks where messages are missing.
- **The real launchd.** The daily run was turned on, took over a new version, was killed and came back, and was taken away with nothing left of it. A small disk was filled to the last byte during a run: no half file stayed, and everything was saved once there was space again.
- **Gemini** reviewed the code eight times. What it found was looked up in the code first; most of it was real. What was real is mended and has a test now; for the last points another agent wrote the tests first.
- **The skill.** 12 tasks in a user's words and 5 more that whoever edits the skill does not see, with a large and a small model. What the small one got wrong led to several changes above. The scores are in [evals/README.md](../evals/README.md).
- **Not tried yet:** a real KakaoTalk on an Intel Mac or on macOS 13 to 15 (of 13 only its SQLite, 3.39, with which everything is found as well), and a Mac without Apple's command line tools.

## Not done on purpose

- **Windows.** Another app, another file.
- **An order in album names.** A photo of an album that is fetched a day later gets the next free number. Nothing is mixed up, and the archive knows the order.
