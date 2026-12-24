# Discord Music Bot

## Setup
1. Python 3.10+, FFmpeg, Deno install cheyandi (rendu PATH lo undali). Deno YouTube ki kavali.
   Windows: `winget install Gyan.FFmpeg` and `winget install DenoLand.Deno`
2. https://discord.com/developers/applications lo New Application, Bot tab lo token copy cheyandi.
3. Bot tab lo **Message Content Intent** ON cheyandi.
4. OAuth2 URL Generator: scopes `bot`, `applications.commands`; permissions: View Channels, Send Messages, Connect, Speak. Aa link tho server ki invite cheyandi.
5. `.env.example` ni `.env` ga rename chesi token pettandi.
6. `pip install -r requirements.txt` then `python bot.py`

## Commands (`!` or `/`)
| Command | Pani |
|---|---|
| join, leave | VC join / leave |
| play, playnext, search | Songs add / search |
| pause, resume, stop | Control |
| skip, skipto, previous, replay | Track change |
| seek, forward, rewind | Time jump |
| queue, nowplaying, history | Info |
| remove, move, shuffle, clear, removedupes | Queue manage |
| volume, loop, filter, autoplay, 247 | Settings |
| ping, help | Other |

YouTube errors vasthe: `pip install -U "yt-dlp[default]"`
