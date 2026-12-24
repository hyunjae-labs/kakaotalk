# Changelog

[한국어](CHANGELOG.ko.md)

## [0.3.0] - 2026-12-25

**The first public version: find anything in KakaoTalk on your Mac, send messages, and if you want keep everything before it is gone.**

- Search in all messages without opening a chat, also by the text inside saved photos, PDFs and documents. An address, an account or a phone number is found even if nobody wrote what it is.
- Photos, videos, files and voice messages are saved before KakaoTalk stops serving them (after 3 days, or 14 for files and voice messages): every half hour, what is new. Only if you turn it on; without it, a photo of the last 3 days is fetched when you ask for it.
- Messages are kept too: those of a room that you left are still found, and one that was deleted for everyone is shown with what it said, marked as deleted. Say so, and all that was saved from a room is deleted.
- You choose the rooms in your own words. Videos of open chats are left out unless you ask for them.
- If the saving stops or something is missed, you hear it from macOS, and Claude tells you with the next search.
- It sends the messages, photos and files you ask for, and checks that they arrived. Finding something marks nothing as read.
- Made for macOS 13 or later, on Macs with Apple silicon and Intel; so far it was tried on macOS 26 with Apple silicon. Nothing else has to be installed but Apple's command line tools.
