# kakaotalk

**Finds things in KakaoTalk on your Mac, sends messages, and if you want keeps everything before it is gone.** A plugin for Claude Code, not made by Kakao.

Ask Claude for "the account number Mum sent" or "the receipt someone posted in the group last week", and it finds it in a few seconds without opening a chat. Say "tell Minsu I am 10 minutes late", and it sends that. If you want, it also copies messages, photos and files to your Mac before they are gone. That is off at first.

[한국어 README](README.ko.md)

## What you get

- **No chat is opened to find something.** It reads the conversations stored on the Mac, so nothing is marked as read.
- **It sends messages too.** Say "tell Minsu I am 10 minutes late", and it sends that and checks that it arrived. Photos and files too. The chat is opened for a moment, so it is marked as read. The first time, macOS asks once for Accessibility.
- **It knows an address when it sees one.** Hardly anyone writes "address" next to an address. Ask for one, or for an account or phone number, and what looks like it is found.
- **Text in photos and files counts.** Receipts, screenshots, PDFs and Word documents are read by macOS on your Mac. A thing in a photo, such as a pizza, can sometimes be found too.
- **It stays after the deadline.** The address of a photo or video works for 3 days, that of a file or voice message for 14. They are saved before that. If your Mac was off, they can mostly still be fetched until 20 days after they were sent.
- **Long texts are whole.** KakaoTalk on the Mac keeps only the first 4,000 letters of a message. The rest is fetched too, and its words can be searched.
- **Emoji reactions count.** Ask "what did people react to?" or "did anyone put a heart on what I wrote?". Who it was, KakaoTalk does not note on the Mac.
- **Messages stay too.** What KakaoTalk drops from your Mac, for example when you leave a room, is still found. A message that somebody deleted for everyone is shown with what it said, and marked as deleted.
- **Choose rooms in your own words**: "only the family and work rooms", "everything but open chats". If you cannot decide, "all rooms".
- **What is saved is plain files**, named like `2026-12-21_1757_Family_Mum_1.jpg`, in folders by month.

## Install

In Claude Code:

```
/plugin marketplace add hyunjae-labs/clauder
/plugin install kakaotalk@clauder
```

Then say:

> Find the account number Mum sent on KakaoTalk

The first time can take a little longer, while it gets ready. When macOS asks about access to data from other apps, choose **Allow**.

You need macOS 13 or later, KakaoTalk for Mac, signed in, and Apple's command line tools (`xcode-select --install`). Nothing else: no Homebrew.

## Things to say

- Find the cat photo Sol sent me
- Where is the contract file from the estate agent?
- Where did we agree to meet, in the group chat?
- What was it that Minsu sent and deleted again?
- Is the saving working? How much space does it take?
- Keep the hiking club's room too
- Leave the work room out, and delete what you saved from it
- Stop saving KakaoTalk

## What is kept

| | Its address works for | Saved by default |
|---|---|---|
| Photos | 3 days | all rooms |
| Videos | 3 days | all rooms but open chats |
| Files | 14 days | all rooms |
| Voice messages | 14 days | all rooms |
| Messages | no limit, but they can disappear | all rooms |

- What was saved stays until you delete it. When less than 20 GB would be left on the Mac, no more photos and files are saved, and you are told; messages go on.
- If an address expired while your Mac was off, it asks the server that the app itself uses, until 20 days after sending. Nobody promised that this stays so, which is why saving does not wait for it. If that does not help either, it tells you, and until when you can still save it in the app.
- After each start of the Mac, macOS asks once more whether it may access KakaoTalk's data. Ask Claude how to turn on Full Disk Access if you never want to be asked.

## Automatic saving (off at first)

To turn it on, say "save my KakaoTalk automatically". Claude asks two things, which rooms and what to keep, and turns it on. Without it, everything can be searched all the same.

What comes in KakaoTalk does not stay for ever. A few weeks later its servers no longer give out a photo, and when you leave a room its messages are deleted. So this **copies them into a folder on your Mac before they are gone.**

Messages keep coming, so one small program stays on your Mac, and every half hour it copies the messages, photos and files that came since. A photo you get at 2 is there by half past 2. In a month, when KakaoTalk does not open it any more, Claude still finds it.

- It runs **only on the Mac of somebody who asked for it.** The copies are in a folder there and are sent nowhere. If you only search and never turn it on, nothing runs.
- Once a day it looks again for anything that was left out, and tells you if something is wrong.
- When little is new it takes about 2 seconds. While it waits it takes about 15 MB of memory, and it sleeps when the Mac does.
- It never calls Claude, so it uses none of your Claude usage.
- To end it, say "stop saving KakaoTalk".

## Good to know

- **Unofficial.** Not affiliated with Kakao. An update of KakaoTalk can break it until it is fixed.
- **It sends only what you tell it to.** It does not change or delete anything in KakaoTalk, and does not sign in to its servers.
- **Only what KakaoTalk on this Mac has received** can be found or saved, so KakaoTalk has to be running there. After more than two days off, it receives only what was sent since the day before yesterday. You are told when messages are missing; the phone has them.
- **Your data stays on the Mac.** The program sends your conversations nowhere, and photos are read on the Mac. But the messages Claude finds and the photos it opens become part of your conversation with Claude.
- What is saved is not encrypted: messages, photos and the text read from them. The folder can be opened only by your user account.
- **Of a long text from more than 20 days ago** only the first 4,000 letters are there, unless the rest was saved in time.

## Remove

**Before** you remove the plugin, tell Claude: "stop saving my KakaoTalk and get the plugin ready to be removed; keep what was saved". What saves is a program of its own and would go on without the plugin. If the plugin is already gone, paste these two lines into Terminal:

```
launchctl bootout gui/$(id -u)/com.hyunjae-labs.kakaotalk
rm -rf ~/Library/LaunchAgents/com.hyunjae-labs.kakaotalk.plist ~/.local/share/kakaotalk/app
```

What was saved stays in `~/.local/share/kakaotalk`: photos and files in folders, the messages in `archive.db`. Delete that folder if you do not want it.

## How it works

![KakaoTalk's servers, its database on the Mac, the archive folder and Claude](docs/how-en.png)

KakaoTalk for Mac keeps the text it received in an encrypted file, and only an address for each photo or file. This tool opens a copy of that file to search it, copies what is new in it, and fetches the photos and files while their addresses still work. The key is worked out each time from your account number and this Mac's hardware id, and is never stored. To send, it works KakaoTalk's window. How the key is made was first described by [blluv](https://gist.github.com/blluv/8418e3ef4f4aa86004657ea524f2de14).

**Does it find what has just come in?**

- **Messages: yes.** There is no index that has to catch up. Every search reads KakaoTalk's file anew, so a message is found seconds after KakaoTalk on the Mac has received it.
- **Photos have to be fetched first.** Who sent one and when is known at once; the photo itself is fetched on the spot when you ask for it, up to 20 days after it was sent. With automatic saving on, you can see it after that too. The text in it can be searched from then on.

The commands are in [SKILL.md](skills/kakaotalk/SKILL.md), the reasons and how it was checked in the [design notes](docs/DESIGN.md), and what changed in each version in the [changelog](CHANGELOG.md). The longer story is in a [blog post](https://hyunjae-labs.github.io/posts/kakaotalk/) (Korean).

## License

MIT
