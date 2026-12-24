import asyncio, os, random
from urllib.parse import urlparse
import discord, yt_dlp
from discord.ext import commands
from dotenv import load_dotenv

load_dotenv()
PREFIX = os.getenv("PREFIX", "!")
ALLOWED = ("youtube.com", "youtu.be", "soundcloud.com")
FILTERS = {  # name: (ffmpeg filter, speed)
    "off": ("", 1.0),
    "bassboost": ("bass=g=10", 1.0),
    "nightcore": ("aresample=48000,asetrate=48000*1.25", 1.25),
    "vaporwave": ("aresample=48000,asetrate=48000*0.8", 0.8),
    "8d": ("apulsator=hz=0.09", 1.0),
    "karaoke": ("stereotools=mlev=0.03", 1.0),
}
YDL = {"format": "bestaudio/best", "quiet": True, "no_warnings": True,
       "default_search": "ytsearch", "extract_flat": "in_playlist", "playlistend": 100}


async def extract(query):
    def run():
        with yt_dlp.YoutubeDL(YDL) as y:
            return y.extract_info(query, download=False)
    return await asyncio.to_thread(run)


def fmt(sec):
    m, s = divmod(int(sec or 0), 60)
    h, m = divmod(m, 60)
    return f"{h}:{m:02}:{s:02}" if h else f"{m}:{s:02}"


def to_track(info, requester):
    return {"title": info.get("title") or "Unknown",
            "url": info.get("webpage_url") or info.get("url"),
            "id": info.get("id"), "duration": info.get("duration") or 0, "by": requester}


class Source(discord.PCMVolumeTransformer):
    def __init__(self, original, volume, start, speed):
        super().__init__(original, volume)
        self.position, self.step = start, 0.02 * speed

    def read(self):
        data = super().read()
        if data:
            self.position += self.step
        return data


class Player:
    def __init__(self):
        self.queue, self.history = [], []
        self.current = self.channel = self.idle = None
        self.volume, self.loop, self.filter = 0.5, "off", "off"
        self.autoplay = self.stay = False
        self.restart_at = None  # seek / replay / filter change
        self.skipped = False
        self.lock = asyncio.Lock()


class Music(commands.Cog):
    def __init__(self, bot):
        self.bot, self.players = bot, {}

    def get(self, guild):
        return self.players.setdefault(guild.id, Player())

    async def cog_before_invoke(self, ctx):
        await ctx.defer()

    async def cog_check(self, ctx):
        if not ctx.guild:
            raise commands.CheckFailure("Server lo matrame vadandi.")
        if ctx.command.name in ("queue", "nowplaying", "ping", "history"):
            return True
        vc = ctx.voice_client
        if not ctx.author.voice:
            raise commands.CheckFailure("Mundu voice channel join avvandi.")
        if vc and vc.channel != ctx.author.voice.channel:
            raise commands.CheckFailure("Bot unna voice channel ki randi.")
        return True

    async def connect(self, ctx):
        self.get(ctx.guild).channel = ctx.channel
        return ctx.voice_client or await ctx.author.voice.channel.connect(self_deaf=True)

    async def start(self, guild, at=0):
        p, vc = self.get(guild), guild.voice_client
        if not vc or not p.current:
            return
        try:
            info = await extract(p.current["url"])
            if "entries" in info:
                info = info["entries"][0]
            p.current["duration"] = info.get("duration") or p.current["duration"]
            af, speed = FILTERS[p.filter]
            before = f"-reconnect 1 -reconnect_streamed 1 -reconnect_delay_max 5 -ss {at}"
            opts = "-vn" + (f' -af "{af}"' if af else "")
            audio = discord.FFmpegPCMAudio(info["url"], before_options=before, options=opts)
            vc.play(Source(audio, p.volume, at, speed), after=lambda e: asyncio.run_coroutine_threadsafe(
                self.finished(guild, e), self.bot.loop))
        except Exception as e:
            print("Play error:", e)
            await p.channel.send(f"❌ Play cheyyaleka poyanu: **{p.current['title']}**")
            p.current = None
            await self.advance(guild)

    async def finished(self, guild, error):
        if error:
            print("Player error:", error)
        p = self.get(guild)
        async with p.lock:
            if p.restart_at is not None:
                at, p.restart_at = p.restart_at, None
                return await self.start(guild, at)
            done, p.current = p.current, None
            skipped, p.skipped = p.skipped, False
            if done:
                if p.loop == "track" and not skipped:
                    p.queue.insert(0, done)
                else:
                    p.history = (p.history + [done])[-30:]
                    if p.loop == "queue":
                        p.queue.append(done)
            await self.advance(guild, done)

    async def advance(self, guild, last=None):
        p = self.get(guild)
        if not p.queue and p.autoplay and last and "youtu" in last["url"]:
            try:
                mix = await extract(f"https://www.youtube.com/watch?v={last['id']}&list=RD{last['id']}")
                seen = {t["id"] for t in p.history}
                p.queue += [to_track(e, "Autoplay") for e in mix["entries"] if e["id"] not in seen][:1]
            except Exception as e:
                print("Autoplay error:", e)
        if p.queue:
            p.current = p.queue.pop(0)
            await self.start(guild)
            if p.current and p.loop != "track":
                await p.channel.send(f"🎶 Now playing: **{p.current['title']}**")
        elif not p.stay:
            p.idle = asyncio.create_task(self.leave_later(guild))

    async def leave_later(self, guild):
        await asyncio.sleep(300)
        p, vc = self.get(guild), guild.voice_client
        if vc and not p.current and not p.stay:
            await vc.disconnect()

    async def enqueue(self, ctx, query, top=False):
        if query.startswith(("http://", "https://")):
            host = urlparse(query).hostname or ""
            if not any(host == d or host.endswith("." + d) for d in ALLOWED):
                return await ctx.send("YouTube / SoundCloud links matrame.")
        else:
            query = f"ytsearch1:{query}"
        await self.connect(ctx)
        info = await extract(query)
        entries = [e for e in info.get("entries", [info]) if e]
        if not entries:
            return await ctx.send("Em dorakaledu.")
        tracks = [to_track(e, ctx.author.display_name) for e in entries]
        p = self.get(ctx.guild)
        async with p.lock:
            p.queue[0 if top else len(p.queue):0 if top else len(p.queue)] = tracks
            await ctx.send(f"✅ Added: **{tracks[0]['title']}**" if len(tracks) == 1
                           else f"✅ {len(tracks)} songs add ayyayi")
            if p.idle:
                p.idle.cancel()
            if not p.current:
                await self.advance(ctx.guild)

    async def need_song(self, ctx):
        if ctx.voice_client and self.get(ctx.guild).current:
            return True
        await ctx.send("Ippudu em play avvatledu.")
        return False

    async def jump(self, ctx, seconds):
        p = self.get(ctx.guild)
        p.restart_at = max(0, min(int(seconds), max(p.current["duration"] - 1, 0)))
        ctx.voice_client.stop()

    # ---------- commands ----------
    @commands.hybrid_command(aliases=["j"], description="Voice channel join")
    async def join(self, ctx):
        vc = await self.connect(ctx)
        await ctx.send(f"Joined **{vc.channel.name}**")

    @commands.hybrid_command(aliases=["dc", "disconnect"], description="Leave voice channel")
    async def leave(self, ctx):
        if ctx.voice_client:
            p = self.get(ctx.guild)
            p.queue.clear(); p.current = None; p.loop = "off"; p.autoplay = False
            await ctx.voice_client.disconnect()
        await ctx.send("👋 Bye")

    @commands.hybrid_command(aliases=["p"], description="Song name or link play")
    async def play(self, ctx, *, query: str):
        await self.enqueue(ctx, query)

    @commands.hybrid_command(aliases=["pn"], description="Play next")
    async def playnext(self, ctx, *, query: str):
        await self.enqueue(ctx, query, top=True)

    @commands.hybrid_command(description="Top 5 search results")
    async def search(self, ctx, *, query: str):
        info = await extract(f"ytsearch5:{query}")
        lines = [f"{i}. {e['title']}\n<{e['url']}>" for i, e in enumerate(info["entries"], 1)]
        await ctx.send("\n".join(lines) + f"\n\n`{PREFIX}play <link>` vadandi" if lines else "Em dorakaledu.")

    @commands.hybrid_command(description="Pause")
    async def pause(self, ctx):
        if await self.need_song(ctx):
            ctx.voice_client.pause(); await ctx.send("⏸️ Paused")

    @commands.hybrid_command(aliases=["unpause"], description="Resume")
    async def resume(self, ctx):
        if await self.need_song(ctx):
            ctx.voice_client.resume(); await ctx.send("▶️ Resumed")

    @commands.hybrid_command(aliases=["s", "next"], description="Skip song")
    async def skip(self, ctx):
        if await self.need_song(ctx):
            self.get(ctx.guild).skipped = True
            ctx.voice_client.stop(); await ctx.send("⏭️ Skipped")

    @commands.hybrid_command(aliases=["st"], description="Skip to queue position")
    async def skipto(self, ctx, position: int):
        p = self.get(ctx.guild)
        if not await self.need_song(ctx):
            return
        if not 1 <= position <= len(p.queue):
            return await ctx.send("Aa number queue lo ledu.")
        del p.queue[:position - 1]
        p.skipped = True
        ctx.voice_client.stop(); await ctx.send(f"⏭️ {position} ki vellanu")

    @commands.hybrid_command(aliases=["prev", "back"], description="Previous song")
    async def previous(self, ctx):
        p = self.get(ctx.guild)
        if not p.history:
            return await ctx.send("Previous song ledu.")
        await self.connect(ctx)
        prev = p.history.pop()
        if p.current:
            p.queue[:0] = [prev, p.current]
            p.current, p.skipped = None, True
            ctx.voice_client.stop()
        else:
            p.queue.insert(0, prev)
            await self.advance(ctx.guild)
        await ctx.send("⏮️ Previous")

    @commands.hybrid_command(description="Stop and clear queue")
    async def stop(self, ctx):
        p = self.get(ctx.guild)
        p.queue.clear(); p.loop = "off"; p.autoplay = False
        if ctx.voice_client:
            ctx.voice_client.stop()
        await ctx.send("⏹️ Stopped")

    @commands.hybrid_command(aliases=["q"], description="Show queue")
    async def queue(self, ctx, page: int = 1):
        p = self.get(ctx.guild)
        pages = max(1, (len(p.queue) + 9) // 10)
        page = max(1, min(page, pages))
        i = (page - 1) * 10
        lines = [f"`{n}.` {t['title'][:80]} [{fmt(t['duration'])}]" for n, t in enumerate(p.queue[i:i + 10], i + 1)]
        now = p.current["title"] if p.current else "Nothing"
        await ctx.send(f"**Now:** {now}\n" + "\n".join(lines) + f"\nPage {page}/{pages} • Loop: {p.loop}")

    @commands.hybrid_command(aliases=["np"], description="Current song")
    async def nowplaying(self, ctx):
        if await self.need_song(ctx):
            t, pos = self.get(ctx.guild).current, ctx.voice_client.source.position
            n = min(int(pos / t["duration"] * 20), 19) if t["duration"] else 0
            bar = "▬" * n + "🔘" + "▬" * (19 - n)
            await ctx.send(f"🎵 **{t['title']}**\n{bar}\n{fmt(pos)} / {fmt(t['duration'])} • Requested by {t['by']}")

    @commands.hybrid_command(description="Played songs")
    async def history(self, ctx):
        h = self.get(ctx.guild).history[-10:]
        await ctx.send("\n".join(t["title"] for t in reversed(h)) or "History khali.")

    @commands.hybrid_command(aliases=["vol", "v"], description="Volume 0-150")
    async def volume(self, ctx, level: int):
        p = self.get(ctx.guild)
        p.volume = max(0, min(level, 150)) / 100
        if ctx.voice_client and ctx.voice_client.source:
            ctx.voice_client.source.volume = p.volume
        await ctx.send(f"🔊 Volume: {int(p.volume * 100)}%")

    @commands.hybrid_command(aliases=["repeat"], description="off / track / queue")
    async def loop(self, ctx, mode: str = "track"):
        if mode.lower() not in ("off", "track", "queue"):
            return await ctx.send("off / track / queue lo okati ivvandi.")
        self.get(ctx.guild).loop = mode.lower()
        await ctx.send(f"🔁 Loop: {mode.lower()}")

    @commands.hybrid_command(description="Shuffle queue")
    async def shuffle(self, ctx):
        random.shuffle(self.get(ctx.guild).queue); await ctx.send("🔀 Shuffled")

    @commands.hybrid_command(aliases=["rm"], description="Remove song")
    async def remove(self, ctx, position: int):
        q = self.get(ctx.guild).queue
        if not 1 <= position <= len(q):
            return await ctx.send("Aa number queue lo ledu.")
        await ctx.send(f"🗑️ Removed **{q.pop(position - 1)['title']}**")

    @commands.hybrid_command(description="Move song in queue")
    async def move(self, ctx, old: int, new: int):
        q = self.get(ctx.guild).queue
        if not (1 <= old <= len(q) and 1 <= new <= len(q)):
            return await ctx.send("Numbers correct ga ivvandi.")
        q.insert(new - 1, q.pop(old - 1)); await ctx.send("↕️ Moved")

    @commands.hybrid_command(description="Remove duplicates")
    async def removedupes(self, ctx):
        p = self.get(ctx.guild)
        p.queue = list({t["id"]: t for t in p.queue}.values())
        await ctx.send("✅ Duplicates teesesanu")

    @commands.hybrid_command(aliases=["cq"], description="Clear queue")
    async def clear(self, ctx):
        self.get(ctx.guild).queue.clear(); await ctx.send("🧹 Queue cleared")

    @commands.hybrid_command(description="Seek to seconds")
    async def seek(self, ctx, seconds: int):
        if await self.need_song(ctx):
            await self.jump(ctx, seconds); await ctx.send(f"⏩ {fmt(seconds)}")

    @commands.hybrid_command(aliases=["ff"], description="Forward")
    async def forward(self, ctx, seconds: int = 10):
        if await self.need_song(ctx):
            await self.jump(ctx, ctx.voice_client.source.position + seconds); await ctx.send("⏩")

    @commands.hybrid_command(aliases=["rw"], description="Rewind")
    async def rewind(self, ctx, seconds: int = 10):
        if await self.need_song(ctx):
            await self.jump(ctx, ctx.voice_client.source.position - seconds); await ctx.send("⏪")

    @commands.hybrid_command(description="Restart current song")
    async def replay(self, ctx):
        if await self.need_song(ctx):
            await self.jump(ctx, 0); await ctx.send("🔂 Replay")

    @commands.hybrid_command(name="filter", description="off/bassboost/nightcore/vaporwave/8d/karaoke")
    async def audio_filter(self, ctx, name: str):
        name = name.lower()
        if name not in FILTERS:
            return await ctx.send("Filters: " + ", ".join(FILTERS))
        p, vc = self.get(ctx.guild), ctx.voice_client
        p.filter = name
        if vc and p.current:
            await self.jump(ctx, vc.source.position)
        await ctx.send(f"🎛️ Filter: {name}")

    @commands.hybrid_command(description="Autoplay on/off")
    async def autoplay(self, ctx):
        p = self.get(ctx.guild); p.autoplay = not p.autoplay
        await ctx.send(f"♾️ Autoplay: {'ON' if p.autoplay else 'OFF'}")

    @commands.hybrid_command(name="247", description="24/7 mode on/off")
    async def stay_mode(self, ctx):
        p = self.get(ctx.guild); p.stay = not p.stay
        await ctx.send(f"🕒 24/7: {'ON' if p.stay else 'OFF'}")

    @commands.hybrid_command(description="Bot latency")
    async def ping(self, ctx):
        await ctx.send(f"🏓 {round(self.bot.latency * 1000)}ms")


class Bot(commands.Bot):
    def __init__(self):
        intents = discord.Intents.default()
        intents.message_content = True
        super().__init__(command_prefix=PREFIX, intents=intents,
                         allowed_mentions=discord.AllowedMentions.none())

    async def setup_hook(self):
        await self.add_cog(Music(self))
        await self.tree.sync()

    async def on_ready(self):
        print(f"Logged in as {self.user}")

    async def on_command_error(self, ctx, error):
        print("Error:", error)
        await ctx.send(f"⚠️ {error}")


Bot().run(os.environ["DISCORD_TOKEN"])
