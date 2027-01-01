# Changelog

[한국어](CHANGELOG.ko.md)

## [0.4.3] - 2027-01-01

**Messages can be sent to rooms where KakaoTalk shows a notice.**

### What was wrong

In some rooms KakaoTalk shows a notice, such as the one that someone who is not your friend invited you. It was taken for a text that you had not sent yet, and nothing was sent.

### How it is fixed

- Only the field that can be typed in is looked at now, so a notice no longer stops a message.
- A text that you have really begun there is still left alone, and nothing is sent.

### How to update

`claude plugin marketplace update clauder`, then `claude plugin update kakaotalk@clauder`, and restart the open sessions.

## [0.4.2] - 2027-01-01

**Messages can be sent to team chats.**

### What was wrong

KakaoTalk's window puts the word `팀채팅` before the name of a team chat. The room was not recognized by its name then, and nothing was sent.

### How it is fixed

- A team chat is recognized by its name, and messages and files go there like to any other room.
- If another room has the same name, the last message still has to tell which one is meant.

### How to update

`claude plugin marketplace update clauder`, then `claude plugin update kakaotalk@clauder`, and restart the open sessions.

## [0.4.1] - 2026-12-30

**A chat is closed only after everything in it has been sent.**

### What was wrong

After a file was sent, its chat was closed about two seconds later, even if the upload was still going on. KakaoTalk could then ask whether to close the chat while something is being sent.

### How it is fixed

- The chat stays open until KakaoTalk has the message and every file. Large files get more time, up to 15 minutes.
- If that cannot be confirmed, the chat is left open and you are told, so you can look at it.
- If KakaoTalk asks whether to close while something is being sent, the answer is to cancel, and it waits. This was tried with a stand-in window, not yet with KakaoTalk's own question.

### How to update

`claude plugin marketplace update clauder`, then `claude plugin update kakaotalk@clauder`, and restart the open sessions.

## [0.4.0] - 2026-12-29

**Emoji reactions, the whole of long messages, and photos up to 20 days after they were sent.**

- **Reactions:** the search shows which emoji a message got and how many, such as `[reactions: 사랑 2, 체크 1]`. Ask Claude what a room reacted to, or which of your own messages got a heart. Who reacted is not in KakaoTalk's data on the Mac.
- **Long messages:** KakaoTalk for Mac keeps only the first 4,000 letters. The rest is fetched now, and words in it are found. Automatic saving does this by itself; otherwise ask to see the whole message.
- **Photos, videos, files and voice messages** can be fetched until 20 days after they were sent, instead of 3 or 14. Automatic saving uses this for what it missed, for example while the Mac was off, and tries once more what it reported as missed in the last 20 days.

No chat is opened for any of this, so nothing is marked as read.

### Good to know

- After the first 3 or 14 days this depends on a server of KakaoTalk's that may close at any time. So everything is still saved as early as possible.
- What is older than 20 days and was not saved in time cannot be had here.

### How to update

`claude plugin marketplace update clauder`, then `claude plugin update kakaotalk@clauder`, and restart the open sessions.

## [0.3.1] - 2026-12-29

**A message is sent only when it is certain which room is meant.**

### What was wrong

When two rooms could have the same name, for example two friends called 민수 or a group without a name that 민수 is in, a message could go to the wrong one.

### How it is fixed

- Every room that could have the name is compared, also those further down in the list and those whose chat is open. If it stays uncertain, nothing is sent and you are told what to do, for example to give the friend a name that no other has.
- Two rooms with the same name close together in the list, and rooms where the last thing was a call or somebody leaving, no longer stop the sending for no reason.

### Also fixed

- A message that KakaoTalk could not send is marked `(not sent)` in the search, and no longer gives its room an old date.
- A photo fetched with `--get` is still found after KakaoTalk has dropped its message. While a sync is running, the search shows what it found.
- `forget` keeps a room from being saved again, also when KakaoTalk cannot be read at that moment. If you were signed out when you used it, use it once more.
- Automatic saving is reported as off only when it is, and a failed `auto on` leaves nothing behind.
- Photos are found by names of two words, such as `ice cream`, and phone numbers with `+82` are recognised.

### How to update

`claude plugin marketplace update clauder`, then `claude plugin update kakaotalk@clauder`, and restart the open sessions.

## [0.3.0] - 2026-12-25

**The first public version: find anything in KakaoTalk on your Mac, send messages, and if you want keep everything before it is gone.**

- Search in all messages without opening a chat, also by the text inside saved photos, PDFs and documents. An address, an account or a phone number is found even if nobody wrote what it is.
- Photos, videos, files and voice messages are saved before KakaoTalk stops serving them (after 3 days, or 14 for files and voice messages): every half hour, what is new. Only if you turn it on; without it, a photo of the last 3 days is fetched when you ask for it.
- Messages are kept too: those of a room that you left are still found, and one that was deleted for everyone is shown with what it said, marked as deleted. Say so, and all that was saved from a room is deleted.
- You choose the rooms in your own words. Videos of open chats are left out unless you ask for them.
- If the saving stops or something is missed, you hear it from macOS, and Claude tells you with the next search.
- It sends the messages, photos and files you ask for, and checks that they arrived. Finding something marks nothing as read.
- Made for macOS 13 or later, on Macs with Apple silicon and Intel; so far it was tried on macOS 26 with Apple silicon. Nothing else has to be installed but Apple's command line tools.
