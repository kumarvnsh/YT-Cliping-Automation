"""Shotsnip animal & brainrot mode: most-viewed Shorts, re-cut with Shotsnip's own twist, credited, gated.

Turned on by "niche": "animals" in scheduler.json (Studio HQ > Posting rules > Channel content).
Each scheduler tick does at most one of:
  1. a held private upload: check YouTube's verdict; publish it when clean and the posting rules allow,
     or quarantine it (kept private) when YouTube rejects or blocks it;
  2. otherwise, when a cycle is due: find the most-viewed matching Short not used yet, re-cut it full screen
     9:16 with its own sound (no narration, no blurred frame), add one short line of text at the bottom center
     for the first few seconds, and upload it.
The description carries the hook and hashtags only, with no source credit (owner's call, 2026-11-27).
"""
from datetime import datetime, timedelta, timezone
import hashlib
from pathlib import Path
import re
import subprocess
import time
import uuid

ROOT = Path(__file__).resolve().parent
# yt-dlp caches its bare-name ffmpeg probe during replay metadata extraction.
# Make the bundled binary visible before the first probe, not only at download.
_media_bin = Path('D:/YT-Automation-env/bin')
if (_media_bin / 'ffmpeg.exe').is_file():
    import os
    os.environ['PATH'] = str(_media_bin) + os.pathsep + os.environ.get('PATH', '')
WORK = ROOT / 'work' / 'animals'
POSTED = ('uploaded', 'facebook_published')  # 'facebook_published' = posted to Facebook/Instagram only (no YouTube)
CATEGORY = '15'  # Pets & Animals
BABY_CATEGORY = '23'  # Comedy: funny baby clips are not pets


PEOPLE_TAGS = {'baby': ['funny baby', 'funny babies', 'baby', 'Shorts', 'Shotsnip'],
               'kid': ['funny kids', 'kids being kids', 'funny kid', 'Shorts', 'Shotsnip'],
               'fail': ['funny fails', 'fails', 'fail', 'funny', 'Shorts', 'Shotsnip']}
LEAD_TAG = {'animal': '#funnyanimals', 'baby': '#funnybaby', 'kid': '#funnykids', 'fail': '#funnyfails'}


def upload_tags(meta):
    """YouTube category and tags for the upload; a clip with no animal (babies, kids, fails) is filed under Comedy."""
    kind = clip_kind(meta.get('seen'))
    if kind != 'animal':
        return {'categoryId': BABY_CATEGORY, 'tags': PEOPLE_TAGS[kind]}
    return {'categoryId': CATEGORY, 'tags': ['funny animals', 'funny animal video', 'animals', 'Shorts', 'Shotsnip']}
MAX_SECONDS = 60.5  # a whole Short up to a minute is posted uncut (owner, 29 Nov)

DEFAULTS = {
    # Owner (27 Nov): real pets being funny, above all kids and pets together. Cats and dogs first, a few other
    # pets for variety. Titles stay broad anyway (SPECIFIC_ANIMALS), so naming species here only steers the search.
    'queries': ['kids and dogs funny', 'baby and dog funny moments', 'toddler and cat funny', 'baby and cat funny',
                'kid and puppy funny', 'dog protects baby funny', 'cat vs baby', 'dog vs kid', 'baby laughing at dog',
                'kids and pets funny moments', 'toddler and puppy', 'dog babysitting kid funny',
                'funny cats', 'funny dogs', 'funny pets', 'funny cat moments', 'funny dog moments',
                'cat zoomies', 'dramatic cat', 'dog reaction funny', 'puppy being silly', 'husky talking back',
                'golden retriever funny', 'cat knocking things over', 'dog caught red handed', 'dog guilty face',
                'cat jump fail', 'cat vs cucumber', 'pets being dramatic', 'funny kitten', 'funny puppy',
                'funny parrot talking', 'funny hamster', 'funny bunny',
                # Owner (27 Nov): the gecko clip is the channel's most viewed, so small odd pets get their own slots.
                'funny gecko', 'gecko licking eye', 'gecko screaming', 'pet lizard funny', 'bearded dragon funny',
                'funny pet frog', 'funny hedgehog', 'funny ferret',
                # Owner (29 Nov): any animal clip that is funny, dumb, smart, calming or makes people curious,
                # and animal brainrot memes (real footage only; the AI and cartoon checks still apply).
                'smart dog tricks', 'genius cat', 'intelligent animals', 'clever crow', 'smart parrot',
                'dog figures it out', 'animals being derps', 'dumb dog moments', 'cat being stupid',
                'animals doing weird things',
                # 29 Nov: calming and cute-only searches ('calming animal video', 'cute animal sleeping', 'capybara
                # chilling' and so on) were taken out. They only find clips where nothing funny happens, which the
                # funny check below now refuses, so they wasted searches.
                'red panda funny', 'penguin funny', 'goat screaming funny',
                'wild animal funny moment', 'animal brainrot', 'cat meme real', 'dog meme real', 'chipi chipi cat',
                # Owner's reference clips (29 Nov): quick, laugh-out-loud animal Shorts.
                'funny animal video 😂', 'try not to laugh animals', 'ranking the funniest animal moments',
                'animal comedy shorts', 'funniest animal fails', 'animals being idiots'],
    # Owner (29 Nov): Shotsnip also posts funny and dumb kids and people failing at things. Each search comes from
    # one group, and query_mix says how often each group gets a turn. The owner chose an equal split.
    'query_mix': {'animals': 1, 'kids': 1, 'fails': 1},
    'kid_queries': ['funny baby', 'funny babies', 'baby laughing', 'baby reaction funny', 'toddler funny moments',
                    'baby first taste lemon', 'baby dancing', 'toddler being dramatic', 'baby fails', 'twins funny',
                    'baby vs mirror', 'toddler logic', 'baby sneezing funny', 'toddler tantrum funny',
                    'funny kids', 'dumb kid moments', 'kids being kids funny', 'kid logic funny', 'kid fails funny',
                    'kids say the funniest things', 'kid caught lying funny', 'little kid reaction funny',
                    'kids dancing funny', 'brother and sister funny', 'kid tries food first time',
                    'kid outsmarts parents', 'toddler argues with mom',
                    # Owner's reference clips (29 Nov): baby attitude and dad-and-kid moments
                    'baby attitude funny', 'ranking funniest baby reactions', 'baby eating dad food funny',
                    'dad and baby funny', 'baby side eye funny'],
    # Owner (29 Nov): injury fails and breaking-things fails are in too. Only graphic clips are refused (blood, a
    # wound, someone lying still), since YouTube age-restricts those and an age-restricted Short gets no reach.
    'fail_queries': ['funny fails', 'people fail funny', 'epic fail funny', 'instant regret funny',
                     'expectation vs reality funny', 'cooking fail funny', 'dance fail funny', 'wedding fail funny',
                     'gym fail funny', 'diy fail funny', 'trying to look cool fail', 'magic trick fail',
                     'dad fails funny', 'pool fail funny', 'slip fail funny', 'office fail funny',
                     'cake fail funny', 'people being dumb funny', 'fail of the day', 'when you try to be smart fail',
                     'injury fails', 'painful fails', 'that had to hurt', 'skateboard fail', 'bike fail funny',
                     'trampoline fail', 'breaking things fail', 'he broke it instantly', 'expensive fail',
                     'smashing things funny', 'broke the tv fail', 'oops i broke it', 'glass breaking fail',
                     # Owner's reference clips (29 Nov)
                     'crazy epic fails', 'try not to laugh fails', 'fails of the week shorts', 'quick fails'],
    'search_orders': ['viewCount', 'relevance'],  # alternate, so it is not always the same most-viewed few
    'min_views': 500_000,  # owner, 29 Nov: 1M left too few candidates
    # Quality: a reupload farm's clip has views but few likes. Below this like share it is skipped (when likes show).
    'min_like_ratio': 0.01,
    # Owner (29 Nov): the reference clips the owner called funny were mostly quick multi-moment Shorts ("Ranking
    # the funniest animal moments", "Crazy epic fails EP 151", "part 12"), so rankings, parts and compilations
    # under a minute are allowed now. The funny check decides, not the title.
    'skip_title_words': ['tier list', 'minecraft', 'roblox', 'beamng', 'ai generated', 'stick figure',
                         'died', 'death'],
    'recent_channel_gap': 15,     # never take a creator again within their last 15 animal uploads
    'max_source_seconds': 60,
    'private_first': False,       # owner (24 Nov): upload straight to public in its slot; owner handles claims
    'ready_lead_minutes': 60,     # direct mode: start making the next clip this long before its slot
    'check_minutes': 30,          # private_first only: how long a private upload waits for YouTube's check
    'windows_days': [0, 30, 7],   # rotate: all-time, last 30 days, last 7 days (0 = all time)
    'max_channel_subscribers': 5_000_000,  # big media channels Content-ID everything; their clips only get blocked
    'skip_channels': [],
    # Owner (29 Nov): a Short is posted whole, as it is, whatever its length up to a minute. Long funny videos are
    # still used every 3rd turn of each group, cut to the one replayed moment and never over a minute (0 = never).
    'long_form_every': 3,
    'long_min_views': 500_000,
    'long_clip_seconds': 60,      # the most a long-video cut can run (owner, 29 Nov: max 1 min)
    # Owner, 9 Dec: the laptop keeps only qwen3.5:9b and Gemma 4 12B. qwen3.5:9b read all 10 test clips (qwen3-vl 8B
    # crashed or garbled 2 and took up to 3 minutes a clip); Gemma reads text well but scores funny moments too harshly.
    'vision_model': 'qwen3.5:9b',
    'vision_fallback': 'gemma4:12b-it-qat',
    'vision_frames': 8,
    # Owner (29 Nov): two clips in a row were just a baby or an animal doing nothing funny, because only people
    # clips had to be funny. Now every clip, animal and baby included, has to pass the funny check (funny_problem).
    'min_funny_score': 7,         # the vision model's 0-10 "would people laugh" score that passes on its own
    'laugh_comments': 40,         # top comments read per candidate (one API unit per candidate)
    'min_comments': 10,           # fewer comments than this says nothing either way
    'min_laugh_share': 0.15,      # share of top comments laughing (😂 💀 lol lmao haha) that counts as funny
    'no_laugh_share': 0.05,       # below this, with enough comments, the clip is skipped before download
    # Owner (29 Nov): when Shotsnip is not sure a clip is funny, send 2 or 3 of them to Telegram and post the one
    # the owner picks, only after the pick. False = unsure clips are simply refused.
    'ask_owner': True,
    'pick_options': 3,            # unsure clips gathered before asking (at least 2 when the search allows)
    # Owner (30 Nov): no answer within half an hour -> post the best one: highest funny score, then most laughing
    # comments, then most views. Skip all still means none of them.
    'pick_wait_minutes': 30,
    'histold_code': r'D:\YT-Automation',  # where the Telegram bot's code lives
    # Owner (27 Nov): no spoken intro and no blurred frame. The clip fills the 9:16 screen and one short line of
    # text sits at the bottom center for the first few seconds. 0 = no text at all.
    'caption_seconds': 5,
    # 29 Nov: a cycle that found nothing used to wait the full scan_minutes (4 h) before searching again, so three
    # empty cycles in a row meant 12 h with no post. After an empty cycle the next search comes this much sooner.
    'empty_retry_minutes': 20,  # owner, 29 Nov
    # Burned-in text: 'any' refuses every clip with editor text on it (owner, 28 Nov). 'credit' refuses only text
    # that credits someone (an @handle, channel name, app or website) and lets a creator's own caption through.
    'refuse_captions': 'credit',  # owner chose this on 29 Nov
    # 29 Nov: when the laptop loses its internet the search or download cannot even connect. That used to count as
    # a normal cycle (next try 4 h later) and marked every candidate as used. Now the cycle is tried again this soon.
    'offline_retry_minutes': 5,
    # Owner (6 Dec): since 21 Nov single clips re-uploaded whole to YouTube got 0 to 40 views (YouTube matches them to
    # the viral original), while Facebook and Instagram kept working. 'edited': single clips go to Facebook and
    # Instagram only, and YouTube gets narrated Top 3 cuts (youtube_cuts.py). 'raw': the old way, every clip to all three.
    'youtube_mode': 'edited',
    'cut_clips': 3,               # clips per cut, played as #3, #2, #1
    'cut_segment_seconds': 15,    # the last seconds of each clip used in a cut
    'cut_gap_hours': 10,          # at least this long between cuts
    'cut_max_per_day': 2,         # and at most this many in 24 hours
    'cut_pool_hours': 72,         # clips posted in the last 3 days can go into a cut
    'cut_voice': 'chatterbox:0.7:0.4',  # falls back to the Edge voice if Chatterbox fails
}


def settings(config):
    own = config.get('animal_shorts') if isinstance(config.get('animal_shorts'), dict) else {}
    out = {**DEFAULTS, **own}
    if 'query_mix' not in own:  # the owner's own mix always wins; otherwise the growth lab's tested mix does
        import growth_lab_reader
        out['query_mix'] = growth_lab_reader.weights() or out['query_mix']
    return out


def parse_duration(iso):
    m = re.fullmatch(r'P(?:\d+D)?T?(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?', iso or '')
    if not m:
        return 0
    h, mn, s = (int(g or 0) for g in m.groups())
    return h * 3600 + mn * 60 + s


# ---------- discovery ----------

def query_plan(cfg, cycle):
    """Which search runs this cycle. Every query is used once per round, in a different shuffled order each round,
    and the time window and sort order change between rounds, so results keep changing."""
    import random
    queries, windows = list(cfg['queries']), cfg['windows_days']
    orders = cfg.get('search_orders') or ['viewCount']
    rnd, slot = divmod(cycle, len(queries))
    random.Random(rnd).shuffle(queries)
    return queries[slot], windows[rnd % len(windows)], orders[(rnd + slot) % len(orders)]


GROUP_QUERIES = {'animals': 'queries', 'kids': 'kid_queries', 'fails': 'fail_queries'}


def mix_sequence(cfg):
    """One round of search groups, spread out evenly by weight (3:1:1 gives animals, kids, animals, fails, animals).
    A group with no weight or no queries never gets a turn; with no mix at all every search is an animal search."""
    from math import gcd
    from functools import reduce
    mix = {g: int(w) for g, w in (cfg.get('query_mix') or {'animals': 1}).items()
           if g in GROUP_QUERIES and int(w or 0) > 0 and cfg.get(GROUP_QUERIES[g])}
    if not mix:
        return ['animals']
    step = reduce(gcd, mix.values())
    mix = {g: w // step for g, w in mix.items()}
    total, credit, out = sum(mix.values()), {g: 0 for g in mix}, []
    for _ in range(total):  # smooth weighted round robin
        for g in mix:
            credit[g] += mix[g]
        best = max(credit, key=credit.get)
        credit[best] -= total
        out.append(best)
    return out


def group_turn(cfg, cycle):
    """Which search group this cycle belongs to, and how many turns that group has had before it."""
    seq = mix_sequence(cfg)
    group = seq[cycle % len(seq)]
    return group, (cycle // len(seq)) * seq.count(group) + seq[:cycle % len(seq)].count(group)


def search_plan(cfg, cycle):
    """(group, query, window days, sort order) for this cycle. Groups take turns by query_mix, and each group
    walks through its own queries with query_plan, so no group repeats a search before using all of its own."""
    group, turn = group_turn(cfg, cycle)
    query, days, order = query_plan({**cfg, 'queries': cfg[GROUP_QUERIES[group]]}, turn)
    return group, query, days, order


def recent_channels(state, limit):
    """Channel IDs and names of the last `limit` animal uploads, so one creator does not fill the feed."""
    rows = [r.get('source') or {} for r in state.get('uploads', [])
            if r.get('status') in POSTED and (r.get('source') or {}).get('game') == 'animals'][-limit:] if limit else []
    return {x for r in rows for x in (r.get('channel_id'), str(r.get('channel') or '').strip().casefold()) if x}


def score(views, likes):
    """Views matter, but a well-liked clip beats a slightly bigger one that people scrolled past."""
    import math
    ratio = (likes / views) if views and likes is not None else 0.03
    return math.log10(max(views, 1)) + 25 * min(ratio, 0.08)


def rank(items, used, own_channel, cfg, subscribers=None, long=False, avoid_channels=(), drops=None):
    """Eligible Shorts (or long compilations when long=True), best first by views and like share.

    drops, when given, counts why each search result was skipped, so an empty cycle says what emptied it."""
    drops = {} if drops is None else drops

    def drop(why):
        drops[why] = drops.get(why, 0) + 1
    low, high = (240, 3 * 3600) if long else (1, cfg['max_source_seconds'])
    min_views = cfg['long_min_views'] if long else cfg['min_views']
    out, subscribers = [], subscribers or {}
    skip = {str(x).casefold() for x in cfg.get('skip_channels', [])} | set(avoid_channels)
    bad_words = [] if long else [str(w).casefold() for w in cfg.get('skip_title_words', [])]
    for v in items:
        cid = v['snippet'].get('channelId')
        title = v['snippet'].get('title', '')
        description, tags = v['snippet'].get('description', ''), v['snippet'].get('tags')
        stats, status = v.get('statistics', {}), v.get('status', {})
        seconds = parse_duration(v.get('contentDetails', {}).get('duration'))
        views = int(stats.get('viewCount') or 0)
        likes = int(stats['likeCount']) if stats.get('likeCount') is not None else None
        why = ('already used' if v['id'] in used
               else 'own or made for kids' if cid == own_channel or status.get('madeForKids')
               else 'channel too big' if subscribers.get(cid, 0) > cfg['max_channel_subscribers']
               else 'creator posted recently' if (str(v['snippet'].get('channelTitle', '')).strip().casefold() in skip
                                                  or cid in skip)
               else 'skip word in title' if any(w in title.casefold() for w in bad_words)
               else 'cartoon or AI words' if synthetic_words(title, description, tags)
               else 'repost words' if repost_words(title, description, tags)
               else 'wrong length' if not low <= seconds <= high
               else 'under min views' if views < min_views
               else 'low like share' if likes is not None and views and likes / views < cfg.get('min_like_ratio', 0)
               else None)
        if why:
            drop(why)
            continue
        out.append({'id': v['id'], 'title': title,
                    'description': v['snippet'].get('description', ''), 'tags': v['snippet'].get('tags', []),
                    'channel': v['snippet'].get('channelTitle', ''), 'channel_id': v['snippet'].get('channelId'),
                    'views': views, 'likes': likes, 'seconds': seconds, 'score': score(views, likes),
                    'long': long, 'url': (f"https://www.youtube.com/watch?v={v['id']}" if long
                                          else f"https://www.youtube.com/shorts/{v['id']}")})
    return sorted(out, key=lambda c: c['score'], reverse=True)


# Words a cartoon or AI-made "animal" clip gives itself away with in its title, description or tags.
SYNTHETIC_WORDS = set('''ai aiart aivideo aivideos aigenerated aianimation aianimals aicat aicats aidog aidogs aipets
aistory aishorts animation animations animated animator cartoon cartoons cartoony cgi pixar 3danimation
sora veo veo3 kling klingai midjourney hailuo runwayml statue statues sculpture topiary'''.split())


def synthetic_words(title, description='', tags=()):
    """The words that mark a source as a cartoon or AI-generated clip, not real footage (empty when none)."""
    text = ' '.join([str(title or ''), str(description or '')[:500], ' '.join(map(str, tags or []))]).casefold()
    return sorted(set(re.findall(r"[a-z0-9]+", text)) & SYNTHETIC_WORDS)


# Words that mark a source as a repost from another app or creator, which nearly always carries that app's
# watermark or the first creator's handle on the video (owner, 28 Nov: no watermarks, no other channel's name).
REPOST_WORDS = set('''tiktok tiktoks douyin kwai likee snackvideo capcut triller repost reposted reupload
reuploaded'''.split())
REPOST_PHRASES = ('credit to', 'credits to', 'cr:', 'dm for credit', 'dm for removal', 'all credits', 'via @')


def repost_words(title, description='', tags=()):
    """What marks a source as a repost from another app or creator (empty when nothing does)."""
    text = ' '.join([str(title or ''), str(description or '')[:500], ' '.join(map(str, tags or []))]).casefold()
    words = sorted(set(re.findall(r"[a-z0-9]+", text)) & REPOST_WORDS)
    return words + [p for p in REPOST_PHRASES if p in text]


# ---------- is it actually funny ----------

# What a viewer types when a clip made them laugh. Read from the top comments, which YouTube already sorts by likes.
# 😭 and "I'm crying" are left out on purpose: people use them just as much for "so cute" and sad clips.
LAUGH_EMOJI = ('😂', '🤣', '💀', '😆', '😹', '☠')
LAUGH_RE = re.compile(r"\b(lo+l+|lmf?a+o+|(ha){2,}h?|(he){2,}|rofl|hilarious|funniest|so funny|i'?m dying|"
                      r"i'?m dead|bro what|nah+ bro)\b", re.IGNORECASE)


def laughs(text):
    """True when a comment is someone laughing."""
    text = str(text or '')
    return any(e in text for e in LAUGH_EMOJI) or bool(LAUGH_RE.search(text))


def laugh_signal(yt, video_id, count=40):
    """{'comments': n, 'laughing': k, 'share': k / n} from the clip's top comments, or None when comments are off
    or the API call fails (then the vision check decides alone).

    A newborn photoshoot or a dog just sitting there gets "so cute" and "beautiful"; a funny clip gets 😂 and
    "lmao". That difference is the most reliable funny signal Shotsnip can read without watching the clip."""
    try:
        items = yt.commentThreads().list(part='snippet', videoId=video_id, maxResults=min(int(count), 100),
                                         order='relevance', textFormat='plainText').execute().get('items', [])
    except Exception:
        return None
    texts = [((i.get('snippet') or {}).get('topLevelComment') or {}).get('snippet', {}).get('textDisplay', '')
             for i in items]
    texts = [t for t in texts if t]
    if not texts:
        return None
    k = sum(laughs(t) for t in texts)
    return {'comments': len(texts), 'laughing': k, 'share': round(k / len(texts), 3)}


def no_laughs(signal, cfg):
    """Why a candidate is skipped before it is even downloaded: plenty of comments and almost nobody laughing."""
    if signal and signal['comments'] >= cfg['min_comments'] and signal['share'] < cfg['no_laugh_share']:
        return f"not funny: {signal['laughing']} of {signal['comments']} top comments laugh"
    return None


def funny_problem(look, signal, cfg):
    """None when the clip is funny enough to post, else why not. Applies to every clip: animals, babies, kids and
    fails alike (owner, 29 Nov: 'not funny, just random animal or baby video').

    Two signals: the vision model's 0-10 funny score, and how many of the top comments are laughing. Either one
    strong enough passes, as long as the other does not clearly disagree. With neither signal there is no post."""
    score = look.get('funny_score')
    share = signal['share'] if signal and signal['comments'] >= cfg['min_comments'] else None
    need = cfg['min_funny_score']
    if score is not None and score >= need and (share is None or share >= cfg['no_laugh_share']):
        return None
    if share is not None and share >= cfg['min_laugh_share'] and (score is None or score >= need - 2):
        return None
    if share is not None and share >= 2 * cfg['min_laugh_share'] and (score is None or score >= need - 4):
        return None
    said = [f'funny score {score}/10' if score is not None else 'no vision score']
    said.append(f"{signal['laughing']} of {signal['comments']} top comments laugh" if signal else 'no comments')
    return f"not funny enough ({', '.join(said)}): {look.get('punchline') or look.get('seen', '')[:100]}"


def discover(yt, cfg, cycle, used, own_channel, long=False, avoid_channels=(), drops=None):
    group, query, days, order = search_plan(cfg, cycle)
    if long:
        query += ' compilation'
    params = dict(part='id', q=query, type='video', order=order,
                  videoDuration=('medium' if cycle % 2 else 'long') if long else 'short',
                  maxResults=50, safeSearch='moderate')
    if days:
        params['publishedAfter'] = (datetime.now(timezone.utc) - timedelta(days=days)).strftime('%Y-%m-%dT%H:%M:%SZ')
    ids = [i['id']['videoId'] for i in yt.search().list(**params).execute().get('items', [])]
    if not ids:
        return query, []
    items = yt.videos().list(part='snippet,contentDetails,statistics,status', id=','.join(ids)).execute().get('items', [])
    channels = sorted({v['snippet']['channelId'] for v in items})
    subscribers = {}
    for n in range(0, len(channels), 50):
        for ch in yt.channels().list(part='statistics', id=','.join(channels[n:n + 50])).execute().get('items', []):
            subscribers[ch['id']] = int(ch.get('statistics', {}).get('subscriberCount') or 0)
    return query, rank(items, used, own_channel, cfg, subscribers, long=long, avoid_channels=avoid_channels,
                       drops=drops)


def maybe_funny(look, signal, cfg):
    """True for a clip that missed the funny bar but not by much: worth showing the owner instead of throwing away.
    Clearly flat clips (score 0-2, or a big comment section where nobody laughs) are never sent."""
    score = look.get('funny_score')
    if score is not None and score <= 2:
        return False
    if no_laughs(signal, cfg):
        return False
    share = signal['share'] if signal and signal['comments'] >= cfg['min_comments'] else None
    return ((score is not None and score >= cfg['min_funny_score'] - 3)
            or (share is not None and share >= cfg['no_laugh_share'] * 1.6))


# ---------- asking the owner on Telegram ----------

PICKS = WORK / 'picks'


def preview(video, folder):
    """A small copy for Telegram (bots may upload 50 MB; a finished Short can be bigger)."""
    from live_clipper import ffmpeg
    out = folder / 'preview.mp4'
    r = subprocess.run([ffmpeg(), '-y', '-v', 'error', '-i', str(video), '-vf', 'scale=540:-2', '-c:v', 'libx264',
                        '-preset', 'veryfast', '-crf', '30', '-c:a', 'aac', '-b:a', '96k', '-movflags', '+faststart',
                        str(out)], capture_output=True, timeout=300)
    return out if r.returncode == 0 and out.is_file() else Path(video)


NUMBER_ASS = """[Script Info]
ScriptType: v4.00+
PlayResX: 540
PlayResY: 960

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: N,Arial,150,&H0000FFFF,&H0000FFFF,&H00000000,&H99000000,1,0,0,0,100,100,0,0,3,14,0,7,28,28,28,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
Dialogue: 0,0:00:00.00,9:59:59.00,N,,0,0,0,,{number}
"""


def numbered_preview(video, number, folder):
    """The small Telegram copy with a big yellow number in the top-left corner for the whole clip, so in the album
    it is always clear which clip is 1, 2 or 3 (owner, 30 Nov: captions alone were confusing). Falls back to the
    plain preview when the number cannot be drawn."""
    from live_clipper import ffmpeg
    folder = Path(folder)
    (folder / f'pick{number}.ass').write_text(NUMBER_ASS.replace('{number}', str(number)), encoding='utf-8')
    out = folder / f'pick{number}.mp4'
    r = subprocess.run([ffmpeg(), '-y', '-v', 'error', '-i', str(Path(video).resolve()),
                        '-vf', f'scale=540:-2,ass=pick{number}.ass', '-c:v', 'libx264', '-preset', 'veryfast',
                        '-crf', '30', '-c:a', 'aac', '-b:a', '96k', '-movflags', '+faststart', out.name],
                       cwd=folder, capture_output=True, timeout=300)  # relative .ass name: no Windows path escaping
    return out if r.returncode == 0 and out.is_file() else preview(video, folder)


def telegram(cfg):
    """The Telegram bot's control module from the Histold repo on the same laptop, or None when it is not there."""
    import importlib
    import sys
    code = str(Path(cfg['histold_code']))
    if not (Path(code) / 'src' / 'telegram_control.py').is_file():
        return None
    if code not in sys.path:
        sys.path.insert(0, code)
    return importlib.import_module('src.telegram_control')


def _html(text):
    from html import escape
    return escape(str(text or ''))


def _views(n):
    """812000 -> 812K, 1530000 -> 1.5M."""
    n = int(n or 0)
    return f'{n / 1e6:.1f}'.rstrip('0').rstrip('.') + 'M' if n >= 1_000_000 else f'{n // 1000}K' if n >= 1000 else str(n)


def ask_owner(options, query, cfg, send=None):
    """Write a pick request and send the clips to the owner's Telegram with Post 1 / 2 / 3 / Skip buttons.

    Returns the pick record, or None when the owner could not be asked (bot missing or Telegram failed): then
    nothing waits and the unsure clips are simply not posted."""
    pick_id = f"{datetime.now():%Y%m%d-%H%M%S}-{uuid.uuid4().hex[:6]}"
    PICKS.mkdir(parents=True, exist_ok=True)
    request = PICKS / f'{pick_id}.json'
    record = {'id': pick_id, 'query': query, 'created_at': time.time(), 'options': options}
    request.write_text(__import__('json').dumps(record, indent=2, ensure_ascii=False), encoding='utf-8')
    videos = []
    for n, o in enumerate(options, 1):  # one short line per clip: the album shows the caption under each video
        laughs = o['source'].get('laughs') or {}
        said = f"😂 {laughs['laughing']}/{laughs['comments']} laughing" if laughs else '😂 comments off'
        score = o['source'].get('funny_score')
        score = f'{score:g}' if isinstance(score, (int, float)) else '?'
        clip = Path(o['file'])
        shown = numbered_preview(clip, n, clip.parent) if clip.is_file() else Path(o['preview'])
        videos.append((shown, f"<b>{n}</b> · {_html(o['title'])}\n{said} · funny {score}/10 · "
                       f"{_views(o['source'].get('views', 0))} views"))
    text = (f"🐾 <b>Shotsnip pick</b> · {len(options)} clips I'm not sure are funny\n"
            f"Tap one to post it in the next slot. No answer in {cfg['pick_wait_minutes']} min: I post the funniest.")
    offers = [('shotsnip_pick', {'id': pick_id, 'choice': str(n)}, f'✅ {n}') for n in range(1, len(options) + 1)]
    offers.append(('shotsnip_pick', {'id': pick_id, 'choice': 'skip'}, '⏭ Skip'))
    if send is None:
        tc = telegram(cfg)
        if tc is None:
            request.unlink(missing_ok=True)
            return None
        send = tc.notify_videos
    status = send(videos, text, offers)
    if status != 'sent':
        request.unlink(missing_ok=True)
        return None
    return {'id': pick_id, 'asked_at': time.time(), 'count': len(options)}


def best_option(options):
    """The owner's rule when they do not pick in time: highest funny score, then most laughing comments, then most
    views."""
    def key(o):
        src = o.get('source') or {}
        laughs = src.get('laughs') or {}
        return (src.get('funny_score') or 0, laughs.get('share') or 0, src.get('views') or 0)
    return max(options, key=key) if options else None


def pick_answer(pick, cfg):
    """('waiting' | 'skip' | 'expired' | 'chosen' | 'auto', option or None) for an open pick. 'auto' is the best
    option once the owner has not answered in pick_wait_minutes."""
    import json
    request, answer = PICKS / f"{pick['id']}.json", PICKS / f"{pick['id']}.choice.json"
    try:
        options = json.loads(request.read_text(encoding='utf-8'))['options']
    except (OSError, ValueError, KeyError):
        return 'expired', None
    try:
        choice = str(json.loads(answer.read_text(encoding='utf-8')).get('choice'))
    except (OSError, ValueError):
        choice = None
    if choice is None:
        late = time.time() - pick['asked_at'] > cfg['pick_wait_minutes'] * 60
        return ('auto', best_option(options)) if late else ('waiting', None)
    if choice == 'skip':
        return 'skip', None
    if choice.isdigit() and 1 <= int(choice) <= len(options):
        return 'chosen', options[int(choice) - 1]
    return 'skip', None


def pick_number(pick, option):
    """'2' for the second option of a pick, read back from the pick request."""
    import json
    try:
        options = json.loads((PICKS / f"{pick['id']}.json").read_text(encoding='utf-8'))['options']
        return str(next(n for n, o in enumerate(options, 1) if o.get('file') == option.get('file')))
    except Exception:
        return f'"{option.get("title", "")}"'


def tell_owner(cfg, text):
    """A plain Telegram note to the owner. Never raises: a missed note must not stop a post."""
    try:
        tc = telegram(cfg)
        return tc.notify(text) if tc else 'not_configured'
    except Exception as exc:
        return 'failed: ' + type(exc).__name__


def settle_pick(state, animal, cfg):
    """Act on the owner's answer: the chosen clip becomes the next one to post, in its normal slot."""
    import scheduled_clips as sc
    pick = animal.get('pick')
    if not pick:
        return None
    outcome, option = pick_answer(pick, cfg)
    if outcome == 'waiting':
        return 'waiting'
    if outcome in ('chosen', 'auto'):
        if animal.get('ready'):
            return 'waiting'  # a clip is already queued; the chosen one goes right after it
        if not Path(option['file']).is_file():
            outcome = 'missing'
        else:
            animal['ready'] = {k: option[k] for k in ('file', 'sha256', 'source', 'title')}
            who = 'Owner picked' if outcome == 'chosen' else 'No answer in time; auto-picked'
            sc.progress(state, 'queued', f"{who} \"{option['title']}\"; it posts in the next slot")
            if outcome == 'auto':
                tell_owner(cfg, f"🐾 Shotsnip pick · no answer in {cfg['pick_wait_minutes']} min, so I went with "
                                f"{pick_number(pick, option)} (funniest). It posts in the next slot.")
    for name in (f"{pick['id']}.json", f"{pick['id']}.choice.json"):
        (PICKS / name).unlink(missing_ok=True)
    animal.pop('pick')
    if outcome not in ('chosen', 'auto'):
        # Nothing to post: search again after empty_retry_minutes, not a full 4 h scan slot after the ask.
        animal.setdefault('empty_since', time.time())
        sc.progress(state, 'queued', f'Unsure clips not posted ({outcome}); searching again')
    sc.save(sc.WORK / 'state.json', state)
    return outcome


# ---------- long-form: the most-replayed moment ----------

def replay_peak(heatmap, duration):
    """The second viewers replay most, from YouTube's most-replayed graph; None when the video has no graph.

    That spike is nearly always the punchline: people drag back to watch the fall or the reaction again. Each
    point is smoothed with its neighbours so one noisy bar does not win. The opening is skipped, because everyone
    watches it, so it always looks "most replayed"."""
    points = sorted(heatmap or [], key=lambda h: h['start_time'])
    if not points:
        return None
    intro = min(60.0, duration * 0.05)
    best, top = None, -1.0
    for n, h in enumerate(points):
        if h['end_time'] <= intro:
            continue
        near = points[max(0, n - 1):n + 2]
        value = h['value'] * 2 + sum(x['value'] for x in near) - h['value']
        if value > top:
            best, top = (h['start_time'] + h['end_time']) / 2, value
    return best


def long_window(c, cfg):
    """(start, end, peak) of the part of a long funny video to download, at most a minute: the replay peak sits
    three quarters of the way in, so the setup comes before it and the reaction after. cut_to_punchline then
    trims it to the one clip that holds the peak. None when YouTube shows no replay graph."""
    import yt_dlp
    opts = {'quiet': True, 'skip_download': True}
    if (ROOT / 'cookies.txt').exists():
        opts['cookiefile'] = str(ROOT / 'cookies.txt')
    with yt_dlp.YoutubeDL(opts) as ydl:
        info = ydl.extract_info(c['url'], download=False)
    duration = info.get('duration') or c['seconds']
    peak = replay_peak(info.get('heatmap'), duration)
    if peak is None:
        return None
    clip = min(cfg['long_clip_seconds'], 60)
    start = max(0, round(peak - 0.75 * clip))
    return start, min(round(duration), start + clip), round(peak, 1)


def scene_cuts(src, threshold=0.3):
    """Seconds where the picture hard-cuts to a new shot. In a compilation that is where one clip ends."""
    from live_clipper import ffmpeg
    r = subprocess.run([ffmpeg(), '-v', 'info', '-i', str(src), '-vf', f"select='gt(scene,{threshold})',showinfo",
                        '-an', '-f', 'null', '-'], capture_output=True, timeout=300)
    text = r.stderr.decode(errors='replace')
    return sorted({round(float(t), 2) for t in re.findall(r'pts_time:([0-9.]+)', text)})


def punchline_span(cuts, peak, length, clip=60, min_len=8, after=2.0):
    """(start, end) of the one compilation clip that holds the replay peak, so the post is a single funny moment
    with its own setup and payoff instead of 30 seconds that start mid-clip and end in the next one.

    The span runs from the last cut before the peak to the first cut at least `after` seconds past it (the
    reaction). Very short clips borrow the next one, and nothing runs past `clip` seconds (owner: max 1 min), with
    the peak three quarters of the way in when it has to be shortened."""
    cuts = [x for x in cuts if 0 < x < length]
    start = max([0.0] + [x for x in cuts if x <= peak - 0.5])
    later = [x for x in cuts if x >= peak + after]
    end = later[0] if later else float(length)
    for x in later[1:]:
        if end - start >= min_len:
            break
        end = x
    if end - start < min_len:
        start = max(0.0, end - min_len)
    if end - start > clip:
        start = max(start, peak - 0.75 * clip)
        end = min(end, start + clip)
    return round(start, 2), round(end, 2)


def cut_to_punchline(src, peak, folder, clip=60):
    """The downloaded window trimmed to the single clip around the replay peak (see punchline_span)."""
    from commentary import media_seconds
    from live_clipper import ffmpeg
    length = media_seconds(src)
    start, end = punchline_span(scene_cuts(src), peak, length, clip)
    if start <= 0.05 and end >= length - 0.05:
        return src, (start, end)
    out = folder / 'moment.mp4'
    r = subprocess.run([ffmpeg(), '-y', '-v', 'error', '-ss', f'{start:.2f}', '-i', str(src), '-t', f'{end - start:.2f}',
                        '-c:v', 'libx264', '-preset', 'veryfast', '-crf', '16', '-c:a', 'aac', '-b:a', '192k', str(out)],
                       capture_output=True, timeout=300)
    if r.returncode != 0 or not out.is_file():
        return src, (0.0, length)  # a failed trim keeps the full window rather than losing the clip
    return out, (start, end)


# ---------- twist ----------

def describe_clip(src, model, frames=8, title='', fallback=None):
    """What happens in the clip, whether it is real camera footage and how funny it is, from a local vision model.

    Returns {'seen': '3 sentences', 'footage': 'real' | 'cartoon' | 'ai' | 'object' | 'game' | '',
    'watermark': True | False, 'caption': True | False, 'marks': 'the logo, name or caption it read',
    'funny_score': 0-10 or None, 'punchline': 'the moment that gets the laugh'}. Everything is empty, False or None
    when the model is unavailable; the funny check then needs the comments to show people laughing."""
    import base64
    import json
    import requests
    from commentary import media_seconds
    from live_clipper import ffmpeg
    empty = {'seen': '', 'footage': '', 'watermark': False, 'caption': False, 'marks': '', 'funny': None,
             'funny_score': None, 'punchline': '', 'graphic': False, 'caption_where': set()}
    try:
        seconds = media_seconds(src)
        images = []
        for n in range(frames):
            r = subprocess.run([ffmpeg(), '-v', 'error', '-ss', f'{seconds * (n + 0.5) / frames:.2f}', '-i', str(src),
                                '-frames:v', '1', '-vf', 'scale=512:-2', '-f', 'image2pipe', '-vcodec', 'mjpeg', '-'],
                               capture_output=True, timeout=60)
            if r.stdout:
                images.append(base64.b64encode(r.stdout).decode())
        if not images:
            return empty
        context = (f'The uploader titled it "{str(title)[:120]}" (titles often oversell; judge the frames).\n'
                   if title else '')
        prompt = (f'These are {len(images)} frames, in order, from one short video. {context}'
                  'Reply with ONLY a JSON object:\n'
                  '{"what": "at most 3 sentences: which animals, babies, kids, people or characters, what they do, and the funny '
                  'moment if there is one. Plain facts only.",\n'
                  ' "footage": "real" if this is real camera footage of real animals or real people; "cartoon" if it is a '
                  'drawn, 2D or 3D animation (Pixar-like characters, big glossy eyes, toy-like colours); "ai" if '
                  'it looks AI-generated (too smooth, melting details, impossible scenes, an animal far '
                  'bigger than real life or made of grass, plants, food or another material); "object" if the '
                  'only animal is a statue, sculpture, toy, costume, inflatable or plush, or the only baby is a doll; '
                  '"game" if it is a video game. Answer "real" ONLY for a living animal or a real person '
                  'filmed with a camera.",\n'
                  ' "watermark": true if ANY frame shows a watermark or logo burned into the video (TikTok, '
                  'Instagram, CapCut, Kwai or any app or channel logo, often small and semi-transparent in a '
                  'corner or moving around), or an @username, channel name or website written on the video; '
                  'false otherwise,\n'
                  ' "caption": true if ANY frame has words added on top of the video by an editor (a caption, '
                  'subtitle, quote, meme text or title in any language); false if the only text is part of the '
                  'real scene, such as a sign, a label or a T-shirt,\n'
                  ' "caption_where": where that added text sits in the frame: "top", "middle", "bottom", '
                  '"top and bottom", or "none" when there is no added text,\n'
                  ' "punchline": "one sentence: the exact moment that makes people laugh, or empty if none",\n'
                  ' "funny_score": 0 to 10, how hard a stranger scrolling Shorts would laugh. 0-2: nothing funny '
                  'happens (a baby photoshoot, a pet sitting or sleeping, a cute animal, a calm or pretty scene, '
                  'someone just smiling or waving). 3-5: mildly amusing or just cute. 6: a small funny moment. 7-8: '
                  'a clear funny, dumb, clumsy or shocking moment (a fail, a pet doing something stupid, a kid '
                  'being dramatic, a perfectly timed reaction). 9-10: laugh-out-loud. Cute is NOT funny. Be strict.,\n'
                  ' "funny": true only when funny_score is 7 or more,\n'
                  ' "graphic": true ONLY for gore: blood, an open wound, a bone sticking out, or someone lying '
                  'still or unconscious; false for falls, slams, painful landings and things breaking,\n'
                  ' "marks": "the exact logo, @username, channel name or caption text you read, or empty"}')
        raw = None
        for name in [model] + ([fallback] if fallback and fallback != model else []):
            response = requests.post('http://127.0.0.1:11434/api/generate', json={
                'model': name, 'images': images, 'stream': False, 'keep_alive': '60s', 'format': 'json', 'think': False,
                'prompt': prompt, 'options': {'temperature': 0.1, 'num_predict': 400, 'num_ctx': 12288}},
                timeout=300)
            if response.status_code == 404:  # that model is not pulled on this laptop: try the fallback
                continue
            response.raise_for_status()
            raw = response.json().get('response', '')
            break
        if raw is None:
            return empty
        try:
            data = json.loads(raw)
        except ValueError:
            data = {'what': raw}
        seen = ' '.join(str(data.get('what') or '').split())[:600]
        footage = str(data.get('footage') or '').strip().casefold()
        marks = ' '.join(str(data.get('marks') or '').split())[:100]
        mark = _yes(data.get('watermark'))
        return {'seen': seen, 'footage': footage if footage in ('real', 'cartoon', 'ai', 'object', 'game') else '',
                'watermark': bool(mark or brand_marks(marks)), 'caption': _yes(data.get('caption')), 'marks': marks,
                'funny': _yes(data.get('funny')) if 'funny' in data else None, 'graphic': _yes(data.get('graphic')),
                'funny_score': _score(data.get('funny_score')),
                'caption_where': text_spots(data.get('caption_where')) if _yes(data.get('caption')) else set(),
                'punchline': ' '.join(str(data.get('punchline') or '').split())[:200]}
    except Exception:
        return empty


def text_spots(where):
    """{'top', 'middle', 'bottom'} from the vision model's answer; {'unknown'} when it gave none it can name."""
    found = {w for w in ('top', 'middle', 'bottom') if w in str(where or '').casefold()}
    return found or {'unknown'}


def hook_place(look):
    """Where our short line goes so it never covers the creator's own burned-in text (owner, 30 Nov: on the cat
    clip both texts sat on top of each other and neither could be read). 'bottom' as usual, 'top' when the
    creator's text is at the bottom, None (no line at all) when both spots are taken or we cannot tell where."""
    spots = look.get('caption_where') or set()
    if not look.get('caption') or not spots or spots == {'middle'}:
        return 'bottom'
    if 'unknown' in spots or {'top', 'bottom'} <= spots:
        return None
    return 'top' if 'bottom' in spots else 'bottom'


def _score(value):
    """The model's 0-10 score as a number, or None when it gave none."""
    try:
        return max(0.0, min(10.0, float(str(value).split('/')[0])))
    except (TypeError, ValueError):
        return None


def _yes(value):
    return value is True or str(value).strip().casefold() == 'true'


ON_VIDEO_BRANDS = REPOST_WORDS | {'instagram', 'snapchat', 'facebook'}


def brand_marks(text):
    """An @handle or app name in text the vision model read off the video."""
    text = str(text or '').casefold()
    return (bool(re.search(r'@\w|\w\.(com|net|tv)\b', text))
            or bool(set(re.findall(r'[a-z0-9]+', text)) & ON_VIDEO_BRANDS))


CREDIT_PHRASES = ('credit', 'follow', 'subscribe', 'via ', 'dm ', 'repost')


def clean_frame(look, captions='any'):
    """None when the video is clean, else why the clip is refused. Owner, 28 Nov: no watermark, logo or other
    channel's name, and no caption burned in by whoever posted it first (a sure sign of a repost).

    captions='credit' lets a plain caption through (a creator's own "Morning chat with my doggo") and still refuses
    one that credits someone; the watermark check below catches handles, apps and websites either way."""
    text = str(look.get('marks') or '').casefold()
    if look.get('caption') and (captions != 'credit' or any(p in text for p in CREDIT_PHRASES)):
        return 'someone else\'s caption burned into the video: ' + (look.get('marks') or '')[:100]
    if look.get('watermark') or brand_marks(look.get('marks')) or brand_marks(look.get('seen')):
        return 'watermark or another channel\'s name on the video: ' + (look.get('marks') or look.get('seen', ''))[:100]
    return None


def real_footage(look):
    """None when the clip may be posted, else why not. Shotsnip posts real footage only: a cartoon, an AI clip
    or a game is refused even when it shows an animal. It posts animals, babies, and (owner, 29 Nov) funny kids and
    people failing at things, injury fails included, but a clip of people only must show a funny moment (the 28 Nov
    school-bus clip of a boy waving was just a boy waving), and nothing graphic (YouTube age-restricts gore)."""
    if look.get('footage') in ('cartoon', 'ai', 'object', 'game'):
        return f"not real footage ({look['footage']}): {look.get('seen', '')[:100]}"
    fake = synthetic_words(look.get('seen', ''))  # the model said "animated" or "cartoon" in its own words
    if fake:
        return f"not real footage ({', '.join(fake)}): {look.get('seen', '')[:100]}"
    gore = sorted(words(look.get('seen')) & GRAPHIC_WORDS)
    if look.get('graphic') or gore:
        return f"too graphic ({', '.join(gore) or 'vision check'}): {look.get('seen', '')[:100]}"
    if shows_animals(look.get('seen')) or shows_babies(look.get('seen')):
        return None
    score = look.get('funny_score')
    if shows_people(look.get('seen')) and (look.get('funny') or (score is not None and score >= 4)):
        return None  # how funny is then up to funny_problem, which can still send a near miss to the owner
    return 'no animals or babies, and no clear funny moment with people: ' + look.get('seen', '')[:120]


def words(text):
    return set(re.findall(r"[a-z]+", str(text or '').casefold()))


# Babies and toddlers: posted like an animal clip, no funny check needed.
BABY_WORDS = set('''baby babies infant infants toddler toddlers newborn newborns twins'''.split())
KID_WORDS = BABY_WORDS | set('''kid kids child children boy boys girl girls son daughter brother sister siblings
schoolboy schoolgirl'''.split())
PEOPLE_WORDS = KID_WORDS | set('''man men woman women person people guy guys lady ladies dad mom father mother
grandma grandpa grandmother grandfather friend friends bride groom chef player teen teens teenager teenagers
husband wife couple worker driver someone'''.split())
# The vision model's own words for gore: refused even if its "graphic" answer came back false. A plain fall or
# "seems hurt" is fine (owner, 29 Nov: injury fails are in).
GRAPHIC_WORDS = set('''blood bloody bleeding wound wounds gore unconscious ambulance stretcher paramedic
paramedics'''.split())


def shows_babies(seen):
    """True when the vision model saw a baby or toddler (owner, 29 Nov: funny baby clips are in the mix)."""
    return bool(words(seen) & BABY_WORDS)


def shows_people(seen):
    return bool(words(seen) & PEOPLE_WORDS)


def clip_kind(seen):
    """'animal', 'baby', 'kid' or 'fail': how the clip is titled, tagged and filed. Any animal makes it an
    animal clip; otherwise babies, then older kids, then grown-ups failing at something."""
    if not seen or shows_animals(seen):
        return 'animal'
    if shows_babies(seen):
        return 'baby'
    return 'kid' if words(seen) & KID_WORDS else 'fail'


def is_baby_clip(seen):
    """A clip with babies and no animal: written, tagged and filed as a funny baby clip."""
    return clip_kind(seen) == 'baby'


# Shotsnip titles stay broad ("funny animal clips", "ragebaiting pets"), never naming the species or a narrow
# detail, so one title style fits the whole channel. A title naming any of these is redrafted.
SPECIFIC_ANIMALS = set('''cat kitten kitty kittens cats dog dogs puppy puppies pup pups doggo doggos pupper husky corgi
retriever labrador poodle chihuahua pug beagle shiba goat goats cow cows calf horse horses pony donkey parrot parrots
bird birds duck ducks goose geese chicken chickens rooster hen capybara capybaras monkey monkeys gorilla raccoon
raccoons hamster hamsters rabbit rabbits bunny bunnies bear bears lion lions tiger tigers fox foxes pig pigs piglet
sheep lamb frog frogs otter otters penguin penguins seal seals elephant elephants giraffe giraffes squirrel squirrels
ferret ferrets lizard lizards snake snakes owl owls hedgehog hedgehogs panda pandas deer kangaroo koala sloth crab
fish shark dolphin whale turtle tortoise alpaca llama camel zebra hippo rhino crow cockatoo mouse mice rat rats'''.split())

# A different few examples each draft. One fixed example list made the 8B model copy the same line every time
# ("This little guy chose chaos" with a new emoji), which the duplicate-title rule then refused for every clip.
TITLE_EXAMPLES = [
    'Ragebaiting pets be like 😭', 'Funny animals with zero chill', 'Pets were NOT having it today',
    'He really thought nobody saw that', 'Kids and pets are a dangerous combo', 'The confidence of this furball',
    'When the baby and the pet team up', 'She did not sign up for this', 'Pets have no sense of personal space',
    'That look of pure betrayal 💀', 'Most dramatic pet on the internet', 'He was NOT ready for that',
    'Absolute menace energy', 'The gang causes problems again', 'Tiny troublemaker, huge attitude',
    'Pets testing their owners patience', 'Who gave this furball permission', 'This is why we cannot have nice things',
]


BABY_TITLE_EXAMPLES = [
    'This baby has zero chill 😭', 'Toddlers are a different species', 'The little one said NO',
    'Babies testing their parents patience', 'Who taught this baby that', 'This kid is running the house',
    'Baby logic is undefeated', 'He was not ready for that 😂',
]


KID_TITLE_EXAMPLES = [
    'Kids are built different 😭', 'This kid has zero chill', 'He really thought that would work',
    'Kid logic is undefeated', 'She is running the house now', 'The confidence of this kid 💀',
    'Parents were NOT ready for this', 'Kids will never stop surprising you',
]

FAIL_TITLE_EXAMPLES = [
    'He really thought he had it 💀', 'Instant regret', 'Confidence was high, results were not',
    'That did NOT go as planned', 'Expectation vs reality hits hard', 'Why would you even try that 😭',
    'Bro chose the hardest way possible', 'The fail nobody saw coming',
]

PEOPLE_STYLE = {
    'baby': (BABY_TITLE_EXAMPLES, 'baby and toddler clips: say this baby, the little one, toddlers, this kid'),
    'kid': (KID_TITLE_EXAMPLES, 'clips of funny and dumb kids: say this kid, kids, the little one, bro, she, he'),
    'fail': (FAIL_TITLE_EXAMPLES, 'clips of people failing at things: say bro, he, she, this guy, people'),
}


def title_style(rng=None, baby=False, kind=None):
    import random
    kind = kind or ('baby' if baby else 'animal')
    if kind in PEOPLE_STYLE:
        pool, who = PEOPLE_STYLE[kind]
        examples = (rng or random).sample(pool, 4)
        return (
            '"title": "a broad, catchy scroll-stopping title, 25-60 chars, in the style of a channel that posts funny '
            + who + ', no names and no narrow '
            'details of the clip; carry it with an energy word or a punchline about the vibe of THIS clip (style '
            'only, never copy these: ' + ' / '.join(examples) + '), max one emoji at the end, NOT the source '
            'title, no hashtags, and sharing no phrase with the recent or refused titles listed above"'
        )
    examples = (rng or random).sample(TITLE_EXAMPLES, 4)
    return (
        '"title": "a broad, catchy scroll-stopping title, 25-60 chars, in the style of a channel that posts funny '
        'pet clips: say animals, pets, this little guy, furballs, the baby or the gang, NEVER the species or breed '
        '(no cat, dog, goat, parrot...) and no narrow details of the clip; carry it with an energy word or a '
        'punchline about the vibe of THIS clip (style only, never copy these: ' + ' / '.join(examples) + '), '
        'max one emoji at the end, NOT the source title, no hashtags, and sharing no phrase with the recent or '
        'refused titles listed above"'
    )


def twist_prompt(c, avoid=(), refused=()):
    seen = f"What happens (seen in the frames): {c['seen']}\n" if c.get('seen') else ''
    recent = ('Recent Shotsnip titles (do not repeat their wording):\n' + '\n'.join(f'- {t}' for t in avoid) + '\n'
              if avoid else '')
    if refused:
        recent += ('Titles you already wrote for this clip that were REFUSED (write something with completely '
                   'different words, not the same line with another emoji):\n'
                   + '\n'.join(f'- {t}' for t in refused) + '\n')
    kind = clip_kind(c.get('seen'))
    return (
        "You are the writer for Shotsnip, a Shorts channel that re-shares viral funny clips of real pets "
        "(cats, dogs and other pets, often with kids), funny babies and kids, and people failing at things, full "
        "screen with one short line of text.\n"
        f"{seen}Source title: {c['title']}\nSource description: {c['description'][:300]}\n"
        f"Tags: {', '.join(c['tags'][:12])}\n{recent}\n"
        "Base the hook on what happens. Reply with ONLY a JSON object:\n"
        '{' + title_style(kind=kind) + ',\n'
        ' "hook": "2 to 6 words of on-screen text shown at the bottom of the video for the first seconds: a '
        'teaser that makes people keep watching without spoiling the moment, e.g. Wait for it... / He was so '
        'confident / Nobody expected this",\n'
        ' "hashtags": ["3 to 5 hashtags like ' + LEAD_TAG[kind] + '"]}'
        + (c.get('style_note') or '')
    )


ANIMAL_WORDS = SPECIFIC_ANIMALS | set('''animal animals pet pets creature creatures wildlife critter critters
buffalo bison bull ox yak gecko iguana chameleon cheetah leopard jaguar wolf wolves hyena meerkat lemur orangutan
chimpanzee chimp ape baboon peacock pigeon swan ostrich emu flamingo toucan eagle hawk seagull gull octopus bee
cattle moose elk reindeer boar guinea chinchilla skunk possum opossum badger beaver walrus puppy kitten insect
spider bat cub cubs calf foal goat lamb quokka redpanda'''.split())


def shows_animals(seen):
    """False only when the vision model looked and saw no animal at all (a game, a cartoon prop, a car crash)."""
    found = {w.rstrip('s') for w in re.findall(r"[a-z]+", str(seen or '').casefold())}
    return not seen or bool(found & {w.rstrip('s') for w in ANIMAL_WORDS})


def too_specific(title):
    """The species words in a title, which keep it from being a broad Shotsnip title."""
    return sorted({w for w in re.findall(r"[a-z]+", str(title).casefold()) if w in SPECIFIC_ANIMALS})


def clean_twist(raw, c):
    def short(text, words, chars):
        text = ' '.join(str(text or '').split()[:words])
        return text if len(text) <= chars else text[:chars].rsplit(' ', 1)[0].strip()
    twist = {
        'title': short(raw.get('title'), 14, 80),
        'hook': short(raw.get('hook'), 7, 40),
        'hashtags': [('#' + re.sub(r'[^A-Za-z0-9]', '', str(t))) for t in (raw.get('hashtags') or [])][:5],
    }
    if not twist['title'] or twist['title'].casefold() == c['title'].casefold():
        raise ValueError('twist title missing or copies the source title')
    named = too_specific(twist['title'])
    if named:
        raise ValueError(f"twist title names a specific animal ({', '.join(named)}); titles stay broad")
    if not twist['hook']:
        raise ValueError('twist is missing its hook')
    twist['hashtags'] = [t for t in twist['hashtags'] if len(t) > 1] or ['#funnyanimals']
    return twist


class TwistFailed(RuntimeError):
    """The writer could not produce a usable title. Says nothing about the clip, so the clip is not burned."""


def write_twist(c, ask=None, tries=5, avoid=(), check=None):
    """check(title) returns a problem or None; a title the upload rules would refuse is redrafted here, so the
    downloaded clip is not wasted on a vague or repeated title."""
    if ask is None:
        from commentary import _ask as ask
    last, refused = None, []
    for _ in range(tries):
        title = ''
        try:
            raw = ask(twist_prompt(c, avoid, refused))
            title = str((raw or {}).get('title') or '').strip()
            twist = clean_twist(raw, c)
            problem = check(twist['title']) if check else None
            if problem:
                raise ValueError(problem)
            return twist
        except Exception as exc:  # a weak draft is redrafted with the refusal shown, never published
            last = exc
            if title and title not in refused:
                refused.append(title)
    raise TwistFailed(f'Could not write a usable twist: {last}')


def description(c, twist):
    """Hook, then hashtags. No source credit, by the owner's choice."""
    lead = LEAD_TAG[clip_kind(c.get('seen'))]
    tags = ' '.join(dict.fromkeys([lead] + twist['hashtags'] + ['#shorts']))
    return f"{twist['hook']}\n\n{tags}"


def current_description(meta):
    """The description to send now. Clips rendered before a layout change are rebuilt from their twist, so a
    clip waiting in the queue goes out with today's layout rather than the one saved when it was cut."""
    if meta.get('twist') and (meta.get('source') or {}).get('channel'):
        return description({**meta['source'], 'seen': meta.get('seen', '')}, meta['twist'])
    return meta.get('description', '')


# ---------- render ----------

def _ass_escape(text):
    return str(text).replace('\\', '＼').replace('{', '｛').replace('}', '｝').replace('\n', ' ')


def _stamp(seconds):
    cs = max(0, round(seconds * 100))
    s, c = divmod(cs, 100)
    m, s = divmod(s, 60)
    h, m = divmod(m, 60)
    return f'{h}:{m:02}:{s:02}.{c:02}'


# Shorts and Reels cover the bottom ~22% (title, channel, caption) and a column of buttons on the right. The text
# sits just above that band, centered, with side margins wide enough to clear the button rail.
TEXT_BOTTOM_MARGIN = 470
TEXT_SIDE_MARGIN = 150
TEXT_TOP_MARGIN = 260  # below the Shorts/Reels top bar, used when the creator's own text is at the bottom


def overlay_ass(twist, duration, caption_seconds=5, place='bottom'):
    """One short line at the bottom center (or top center, see hook_place) for the opening seconds, fading out.
    None when there is no text."""
    if not caption_seconds or not twist.get('hook') or place is None:
        return None
    align, margin = (8, TEXT_TOP_MARGIN) if place == 'top' else (2, TEXT_BOTTOM_MARGIN)
    end = min(duration, float(caption_seconds))
    head = ('[Script Info]\nScriptType: v4.00+\nPlayResX: 1080\nPlayResY: 1920\nWrapStyle: 0\n\n[V4+ Styles]\n'
            'Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, '
            'Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, '
            'Alignment, MarginL, MarginR, MarginV, Encoding\n'
            f'Style: Hook,Arial Black,64,&H00FFFFFF,&H000000FF,&H00000000,&H64000000,1,0,0,0,100,100,0,0,1,6,3,{align},'
            f'{TEXT_SIDE_MARGIN},{TEXT_SIDE_MARGIN},{margin},1\n\n'
            '[Events]\nFormat: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n')
    return head + f"Dialogue: 1,{_stamp(0)},{_stamp(end)},Hook,,0,0,0,,{{\\fad(150,400)}}{_ass_escape(twist['hook'])}\n"


def has_audio(path):
    import av
    with av.open(str(path)) as media:
        return bool(media.streams.audio)


def video_size(path):
    """Display width and height of the first video stream (pixel aspect applied)."""
    import av
    with av.open(str(path)) as media:
        stream = media.streams.video[0]
        width, height = stream.codec_context.width, stream.codec_context.height
        sar = stream.sample_aspect_ratio
        if sar and sar.numerator and sar.denominator:
            width = round(width * sar.numerator / sar.denominator)
        return width, height


def motion_columns(src, seconds, cols=96, rows=54, fps=3):
    """How much changes in each column of the frame over the clip (sum of frame-to-frame differences).

    Low-res grey frames through ffmpeg, so it needs no numpy or OpenCV. Empty list when ffmpeg fails."""
    from live_clipper import ffmpeg
    r = subprocess.run([ffmpeg(), '-v', 'error', '-t', f'{seconds:.2f}', '-i', str(src),
                        '-vf', f'fps={fps},scale={cols}:{rows},format=gray', '-f', 'rawvideo', '-'],
                       capture_output=True, timeout=180)
    size = cols * rows
    data = r.stdout
    if r.returncode != 0 or len(data) < 2 * size:
        return []
    energy = [0] * cols
    previous = data[:size]
    for start in range(size, len(data) - size + 1, size):
        frame = data[start:start + size]
        for i in range(size):
            d = frame[i] - previous[i]
            energy[i % cols] += d if d > 0 else -d
        previous = frame
    return energy


def subject_center(columns, keep):
    """Horizontal center (0..1) of the `keep`-wide window holding the most motion.

    Falls back to the middle when there is too little motion to judge, and prefers the middle on near ties,
    so a calm or evenly busy clip is simply center-cropped."""
    if not columns or keep >= 1:
        return 0.5
    cols = len(columns)
    width = max(1, round(keep * cols))
    total = sum(columns)
    if total <= 0:
        return 0.5
    best, best_score = (cols - width) // 2, -1.0
    for start in range(cols - width + 1):
        share = sum(columns[start:start + width]) / total
        center = (start + width / 2) / cols
        score = share - 0.15 * abs(center - 0.5)  # a small pull toward the middle
        if score > best_score:
            best, best_score = start, score
    return (best + width / 2) / cols


def fill_filter(width, height, center=0.5, out_w=1080, out_h=1920):
    """ffmpeg filter that fills the whole 9:16 frame: crop the source to 9:16 around `center`, then scale.

    A wider source is cut at the sides around the action; a taller one is cut at top and bottom evenly."""
    target = out_w / out_h
    if width / height > target + 0.01:  # wider than 9:16 (landscape, square, 4:5...)
        crop_w = min(width, int(height * target) // 2 * 2)
        x = int(min(max(center * width - crop_w / 2, 0), width - crop_w)) // 2 * 2
        crop = f'crop={crop_w}:{height}:{x}:0'
    elif width / height < target - 0.01:  # taller than 9:16
        crop_h = min(height, int(width / target) // 2 * 2)
        crop = f'crop={width}:{crop_h}:0:{(height - crop_h) // 4 * 2}'
    else:
        crop = None
    scale = f'scale={out_w}:{out_h}:flags=lanczos'
    return f'{crop},{scale}' if crop else scale


def framing(src, seconds):
    """The crop for this clip plus how it was picked, kept in metadata."""
    width, height = video_size(src)
    keep = (height * 1080 / 1920) / width
    if keep >= 0.99:
        return fill_filter(width, height), {'mode': 'fill', 'source': [width, height]}
    try:
        center = subject_center(motion_columns(src, seconds), keep)
        mode = 'subject'
    except Exception:  # ffmpeg missing or timed out: a plain center crop still fills the screen
        center, mode = 0.5, 'center'
    return fill_filter(width, height, center), {'mode': mode, 'center': round(center, 3), 'source': [width, height]}


def render(src, twist, folder, caption_seconds=5, place='bottom'):
    """1080x1920 full screen: the clip cropped to fill 9:16, its own sound, and one bottom-center line of text."""
    from commentary import media_seconds
    from live_clipper import ffmpeg
    duration = min(media_seconds(src), MAX_SECONDS)
    fill, frame_info = framing(src, duration)
    ass = overlay_ass(twist, duration, caption_seconds, place)
    chain = f'[0:v]{fill},fps=30,setsar=1'
    if ass:
        (folder / 'overlay.ass').write_text(ass, encoding='utf-8')
        chain += ',ass=overlay.ass'
    graph = chain + '[out];'
    fmt = 'aformat=sample_rates=48000:channel_layouts=stereo'
    inputs = ['-i', str(src)]
    if has_audio(src):
        graph += f'[0:a]{fmt},loudnorm=I=-14:TP=-1.5:LRA=11[aout]'
    else:  # a silent source still gets a (silent) audio track, which Shorts and Reels expect
        inputs += ['-f', 'lavfi', '-i', 'anullsrc=r=48000:cl=stereo']
        graph += f'[1:a]{fmt}[aout]'
    out = folder / 'short.mp4'
    r = subprocess.run([ffmpeg(), '-y', '-v', 'error', *inputs,
                        '-filter_complex', graph, '-map', '[out]', '-map', '[aout]', '-t', f'{duration:.2f}',
                        '-c:v', 'libx264', '-preset', 'medium', '-crf', '20', '-pix_fmt', 'yuv420p',
                        # CRF alone has no ceiling: grainy clips came out near 9 Mbit/s and 60 MB, which
                        # Instagram refused (1 Dec). 8M peak still looks clean at 1080x1920 30 fps.
                        '-maxrate', '8M', '-bufsize', '16M',
                        # loudnorm works at 192 kHz and passes that on, so without -ar the clips came out at
                        # 96 kHz; Instagram's limit is 48 kHz (29 Nov: a 96 kHz clip was refused by Instagram)
                        '-c:a', 'aac', '-b:a', '160k', '-ar', '48000', '-movflags', '+faststart', out.name],
                       cwd=folder, capture_output=True, timeout=600)
    if r.returncode != 0 or not out.is_file():
        raise RuntimeError('Render failed: ' + r.stderr.decode(errors='replace')[-800:])
    return out, duration, frame_info


def download(c, folder):
    import yt_dlp
    opts = {'format': 'bv*[height<=1920][ext=mp4]+ba[ext=m4a]/b[ext=mp4]/bv*+ba/b',
            'outtmpl': str(folder / 'source.%(ext)s'), 'merge_output_format': 'mp4', 'quiet': True,
            'noprogress': True}
    local = Path(r'D:/YT-Automation-env/bin')  # yt-dlp needs a binary literally named ffmpeg for cutting
    if (local / 'ffmpeg.exe').is_file():
        import os
        opts['ffmpeg_location'] = str(local)
        if str(local) not in os.environ.get('PATH', ''):  # yt-dlp's section downloader only looks on PATH
            os.environ['PATH'] = str(local) + os.pathsep + os.environ.get('PATH', '')
    else:
        from live_clipper import ffmpeg
        opts['ffmpeg_location'] = ffmpeg()
    if (ROOT / 'cookies.txt').exists():
        opts['cookiefile'] = str(ROOT / 'cookies.txt')
    if c.get('start') is not None:  # long-form: only the chosen moment
        from yt_dlp.utils import download_range_func
        opts['download_ranges'] = download_range_func(None, [(c['start'], c['end'])])
        opts['force_keyframes_at_cuts'] = True
    with yt_dlp.YoutubeDL(opts) as ydl:
        ydl.download([c['url'].split('&t=')[0]])
    files = sorted(folder.glob('source.*'))
    if not files:
        raise RuntimeError('Download produced no file')
    return files[0]


BLOCK_SIGNS = ('confirm you', 'not a bot', '429', 'too many requests', 'rate-limit')


# The laptop itself could not reach the internet (no DNS, no route). Nothing about the Short is wrong.
OFFLINE_SIGNS = ('nameresolutionerror', 'failed to resolve', 'getaddrinfo failed', 'name or service not known',
                 'temporary failure in name resolution', 'nodename nor servname', 'unable to find the server at',
                 'failed to establish a new connection', 'network is unreachable', 'no route to host',
                 'errno 11001', 'errno 11002', 'winerror 10051', 'winerror 10065')


def offline(exc):
    import socket
    if isinstance(exc, socket.gaierror) or type(exc).__name__ in ('ServerNotFoundError', 'NameResolutionError'):
        return True
    text = str(exc).casefold()
    return any(sign in text for sign in OFFLINE_SIGNS)


def went_offline(state, animal, number, exc):
    """Undo this cycle so the same search runs again in a few minutes, once the internet is back."""
    import scheduled_clips as sc
    animal['cycles'] = number
    animal.setdefault('offline_since', time.time())
    sc.save(sc.WORK / 'state.json', state)
    sc.progress(state, 'queued', 'The laptop is offline; searching again in a few minutes')
    return {'status': 'offline', 'error': str(exc)[:200]}


def youtube_blocked(exc):
    text = str(exc).casefold()
    return any(sign in text for sign in BLOCK_SIGNS)


# ---------- copyright gate ----------

def verdict(item):
    """'blocked', 'clean' or 'waiting' from a videos.list item (status + contentDetails)."""
    if not item:
        return 'blocked'  # removed by YouTube
    status = item.get('status', {})
    if status.get('uploadStatus') in ('rejected', 'failed', 'deleted') or status.get('rejectionReason'):
        return 'blocked'
    if (item.get('contentDetails', {}).get('regionRestriction') or {}).get('blocked'):
        return 'blocked'
    return 'clean' if status.get('uploadStatus') == 'processed' else 'waiting'


# ---------- cycle ----------

def footage_library(state):
    """Fingerprints of every posted clip; clips posted before fingerprints existed are added from disk once."""
    import clip_fingerprint as fp
    library = fp.Library(WORK / 'fingerprints.json')
    posted = {(r.get('source') or {}).get('video') for r in state.get('uploads', [])
              if r.get('status') in POSTED and (r.get('source') or {}).get('game') == 'animals'}
    held = (state.get('animal') or {}).get('held') or {}
    posted |= {(held.get('source') or {}).get('video'), ((state.get('animal') or {}).get('ready') or {}).get('source', {}).get('video')}
    posted.discard(None)
    if posted - set(library.items):
        fp.backfill(library, WORK, only=posted)
    return library


def cycle(state, config, run_now=False, yt=None):
    import clip_fingerprint as fp
    import scheduled_clips as sc
    import youtube_rules
    cfg = settings(config)
    animal = state.setdefault('animal', {'used': [], 'hashes': [], 'cycles': 0})
    held = animal.get('held')
    if held and held.get('status') in ('pending', 'uncertain'):
        raise RuntimeError('Unresolved animal upload; reconcile the channel before posting more')
    yt = yt or sc.youtube()
    own_channel = sc.read(ROOT / 'channel.json', {}).get('channel_id')

    settle_pick(state, animal, cfg)  # the owner answered on Telegram: the chosen clip becomes the next post
    if animal.get('ready'):  # a finished clip waits for its posting slot (direct-to-public mode)
        return publish_ready(yt, state, config, animal)

    if held:  # 1. a private upload is waiting for YouTube's copyright verdict
        item = (yt.videos().list(part='status,contentDetails', id=held['video_id']).execute().get('items') or [None])[0]
        result = verdict(item)
        if result == 'blocked':
            held.update(status='quarantined', checked_at=sc.now())
            animal.setdefault('quarantined', []).append(held)
            animal.pop('held')
            sc.progress(state, 'queued', f"YouTube blocked the {held['source']['channel']} clip; it stays private")
            return {'status': 'quarantined', 'video_id': held['video_id']}
        if result == 'waiting' or time.time() - held['uploaded_at'] < cfg['check_minutes'] * 60:
            sc.progress(state, 'checking', 'Private upload is waiting for YouTube\'s copyright check')
            return {'status': 'checking', 'video_id': held['video_id']}
        try:
            youtube_rules.check(held['source'], held['title'], state, config, ROOT)
        except youtube_rules.RuleHold as hold:
            if hold.kind == 'spacing':
                sc.progress(state, 'queued', 'Checked clip is clean; ' + str(hold))
                return {'status': 'held_clip_waiting', 'until': hold.wait_until}
            held.update(status='dropped', reason=str(hold))
            animal.setdefault('quarantined', []).append(held)
            animal.pop('held')
            sc.progress(state, 'queued', f'Clean clip dropped: {hold}')
            return {'status': 'dropped', 'reason': str(hold)}
        privacy = sc.setting(config, 'privacy')
        yt.videos().update(part='status', body={'id': held['video_id'], 'status': {
            'privacyStatus': privacy, 'selfDeclaredMadeForKids': False}}).execute()
        record = {**held, 'status': 'uploaded', 'finished_at': sc.now(), 'requested_privacy': privacy}
        state.setdefault('uploads', []).append(record)
        state['last_upload_at'] = state['last_youtube_upload_at'] = time.time()
        animal.pop('held')
        sc.save(sc.WORK / 'state.json', state)
        if privacy == 'public':  # same Facebook Page Reel cross-post as GTA clips; never reverses the YouTube publish
            crosspost_facebook(record, state)
        sc.progress(state, 'published', f"Published \"{held['title']}\" (credit: {held['source']['channel']})")
        return {'status': 'published', 'video_id': held['video_id'],
                'facebook': (record.get('facebook') or {}).get('status'),
                'instagram': (record.get('instagram') or {}).get('status')}

    # 2. make the next clip, when a cycle is due
    every_minutes = config.get('scan_minutes', 240)
    if animal.get('empty_since'):  # the last cycle found nothing: search again sooner instead of losing 4 h
        every_minutes = min(every_minutes, cfg['empty_retry_minutes'])
    if animal.get('offline_since'):  # the last cycle could not reach the internet at all
        every_minutes = min(every_minutes, cfg['offline_retry_minutes'])
    if not run_now and time.time() - animal.get('last_cycle_at', 0) < every_minutes * 60:
        return {'status': 'cycle_not_due'}
    wait = youtube_rules.spacing_wait(state, config)
    lead = cfg['check_minutes'] + 60 if cfg['private_first'] else cfg['ready_lead_minutes']
    if wait and not run_now and wait - time.time() > lead * 60:
        return {'status': 'cycle_not_due', 'until': wait}
    animal['last_cycle_at'] = time.time()
    number = animal['cycles']
    animal['cycles'] = number + 1
    every = cfg['long_form_every']
    # Every group's own 3rd turn cuts the most-replayed moment of a long compilation (fail compilations too, owner 29 Nov).
    group, turn = group_turn(cfg, number)
    long = bool(every) and turn % every == every - 1
    sc.progress(state, 'scanning', f'Looking for the best funny {group} Shorts not posted yet')
    library = footage_library(state)
    drops = {}
    try:
        query, ranked = discover(yt, cfg, number, set(animal['used']), own_channel, long=long,
                                 avoid_channels=recent_channels(state, cfg['recent_channel_gap']), drops=drops)
    except Exception as exc:
        if offline(exc):
            return went_offline(state, animal, number, exc)
        raise
    animal.pop('offline_since', None)
    errors = []
    # Unsure clips wait at most a day for enough company to be shown to the owner (and only while no pick is open).
    asking = bool(cfg['ask_owner']) and not animal.get('pick')
    animal['unsure'] = [o for o in animal.get('unsure') or []
                        if time.time() - o.get('at', 0) < 86400 and Path(o['file']).is_file()]
    for c in ranked[:6]:
        source = {'channel': c['channel'], 'channel_id': c['channel_id'], 'game': 'animals', 'url': c['url'],
                  'video': c['id'], 'views': c['views'], 'query': query, 'mix': group}
        problem = youtube_rules.streamer_problem(source, state, config)
        if problem:
            errors.append(problem)
            continue
        folder = WORK / f"{datetime.now():%Y%m%d-%H%M%S}-{c['id']}"
        folder.mkdir(parents=True, exist_ok=True)
        try:
            signal = laugh_signal(yt, c['id'], cfg['laugh_comments'])
            source['laughs'] = signal
            skip = no_laughs(signal, cfg)
            if skip:  # the comments already say nobody laughed: not worth downloading
                raise RuntimeError(skip)
            if c['long']:
                window = long_window(c, cfg)
                if not window:
                    raise RuntimeError('no most-replayed graph on this video')
                c['start'], c['end'], c['peak'] = window
                c['url'] = f"{c['url']}&t={c['start']}s"
                source.update(url=c['url'], start=c['start'], peak=c['peak'])
            sc.progress(state, 'capturing', f"Downloading {c['views']:,}-view Short by {c['channel']}")
            src = download(c, folder)
            if c['long']:  # keep only the one compilation clip that holds the replayed moment
                src, span = cut_to_punchline(src, c['peak'] - c['start'], folder, cfg['long_clip_seconds'])
                source['moment'] = [round(c['start'] + span[0], 1), round(c['start'] + span[1], 1)]
            hashes = fp.fingerprint(src)
            twin = library.duplicate_of(hashes, skip=c['id'])
            if twin:  # same footage re-uploaded by another channel: never post it again
                raise RuntimeError(f'same footage as {twin}, which Shotsnip already used')
            sc.progress(state, 'finishing', 'Checking the footage and writing the title')
            look = describe_clip(src, cfg['vision_model'], cfg['vision_frames'], c.get('title', ''),
                                 cfg.get('vision_fallback'))
            c['seen'] = look['seen']
            source['funny_score'] = look.get('funny_score')
            problem = real_footage(look) or clean_frame(look, cfg['refuse_captions'])
            if problem:
                raise RuntimeError(problem)
            unfunny = funny_problem(look, signal, cfg)
            unsure = bool(unfunny) and asking and maybe_funny(look, signal, cfg)
            if unfunny and not unsure:
                raise RuntimeError(unfunny)
            import growth_lab_reader  # alternate Shorts get the title style under test (variant) or not (control)
            growth = growth_lab_reader.assign(animal.get('growth_made'))
            c['style_note'] = growth_lab_reader.prompt_note(growth)
            twist = write_twist(c, avoid=youtube_rules.recent_titles(state, ROOT, 8)[-8:],
                                check=lambda t: youtube_rules.title_problem(t, source, state, config, ROOT))
            video, duration, frame_info = render(src, twist, folder, cfg['caption_seconds'], hook_place(look))
            if unsure:  # not sure it is funny: keep it for the owner to choose on Telegram, never post it alone
                meta = {'seen': c.get('seen', ''), 'footage': look['footage'], 'marks': look.get('marks', ''),
                        'framing': frame_info, 'title': twist['title'], 'description': description(c, twist),
                        'twist': twist, 'source': source, 'duration_seconds': duration, 'unsure': unfunny}
                sc.save(folder / 'metadata.json', meta)
                animal.setdefault('unsure', []).append({
                    'file': str(video), 'sha256': hashlib.sha256(video.read_bytes()).hexdigest(), 'source': source,
                    'title': twist['title'][:100], 'seen': look.get('seen', ''), 'punchline': look.get('punchline', ''),
                    'preview': str(preview(video, folder)), 'at': time.time()})
                animal['used'].append(c['id'])
                errors.append(f"{c['id']}: kept for the owner to choose ({unfunny})"[:300])
                if len(animal['unsure']) >= cfg['pick_options']:
                    break
                continue
        except Exception as exc:  # any per-candidate failure: try the next Short
            if offline(exc):  # the internet dropped mid-cycle: keep this Short for the retry
                return went_offline(state, animal, number, exc)
            if youtube_blocked(exc):  # a temporary bot check / rate limit says nothing about this Short
                animal['blocked_at'] = time.time()
                sc.save(sc.WORK / 'state.json', state)
                sc.progress(state, 'queued', 'YouTube is rate-limiting downloads; trying again next cycle')
                return {'status': 'youtube_blocked', 'error': str(exc)[:200]}
            if not isinstance(exc, TwistFailed):  # a good clip the writer stumbled on stays available
                animal['used'].append(c['id'])
            errors.append(f"{c['id']}: {exc}"[:300])
            continue
        library.add(c['id'], hashes, channel=c['channel'])
        animal.pop('empty_since', None)
        digest = hashlib.sha256(video.read_bytes()).hexdigest()
        meta = {'seen': c.get('seen', ''), 'footage': look['footage'], 'marks': look.get('marks', ''), 'framing': frame_info, 'title': twist['title'],
                'description': description(c, twist), 'twist': twist, 'source': source, 'duration_seconds': duration}
        if growth:
            meta['growth'] = growth
            made = animal.setdefault('growth_made', {})
            made[growth['test']] = made.get(growth['test'], 0) + 1
        sc.save(folder / 'metadata.json', meta)
        if cfg['private_first'] and cfg['youtube_mode'] == 'raw':
            return upload_private(yt, video, meta, digest, state, animal, c)
        animal['used'].append(c['id'])
        animal['ready'] = {'file': str(video), 'sha256': digest, 'source': source, 'title': meta['title'][:100]}
        sc.save(sc.WORK / 'state.json', state)
        return publish_ready(yt, state, config, animal)
    if asking and len(animal['unsure']) >= min(2, cfg['pick_options']):
        options = animal['unsure'][:cfg['pick_options']]
        pick = ask_owner(options, query, cfg)
        animal['unsure'] = animal['unsure'][len(options):] if pick else []
        if pick:
            animal['pick'] = pick
            sc.save(sc.WORK / 'state.json', state)
            sc.progress(state, 'queued', f'Not sure these {len(options)} clips are funny; asked the owner on Telegram')
            return {'status': 'asked_owner', 'pick': pick['id'], 'options': len(options)}
    animal.setdefault('empty_since', time.time())
    if drops:
        errors.append('skipped before download: ' + ', '.join(f'{k} {v}' for k, v in sorted(drops.items(), key=lambda x: -x[1])))
    # Every attempt's reasons are kept (the log only shows the last of the three attempts in a tick).
    animal['refusals'] = (animal.get('refusals') or [])[-29:] + [{'at': sc.now(), 'query': query, 'errors': errors[-7:]}]
    sc.save(sc.WORK / 'state.json', state)
    sc.progress(state, 'queued', f'No usable Short for "{query}" this cycle; searching again in about '
                f"{min(config.get('scan_minutes', 240), cfg['empty_retry_minutes'])} min")
    return {'status': 'no_quality_clip', 'query': query, 'errors': errors[-7:]}


def crosspost_facebook(record, state):
    """Post the published Short as a Reel on the Shotsnip Facebook Page and Instagram (best effort, results kept on the record)."""
    import facebook_shotsnip as fb
    import scheduled_clips as sc
    video = Path(record['file'])
    meta = sc.read(video.parent / 'metadata.json', {})
    text = current_description(meta)
    fb.crosspost(record, video, record.get('title', ''), text, ROOT)
    sc.save(sc.WORK / 'state.json', state)
    import instagram_shotsnip as ig  # and as an Instagram Reel, saved separately so a slow IG never hides the FB result
    ig.crosspost(record, video, record.get('title', ''), text, ROOT)
    sc.save(sc.WORK / 'state.json', state)
    if meta:
        meta.update(uploaded=True, uploaded_video_id=record.get('video_id'), facebook=record.get('facebook'),
                    instagram=record.get('instagram'))
        sc.save(video.parent / 'metadata.json', meta)
    return record.get('facebook')


def insert(yt, video, meta, privacy):
    from googleapiclient.http import MediaFileUpload
    return yt.videos().insert(part='snippet,status', body={
        'snippet': {'title': meta['title'][:100], 'description': current_description(meta), **upload_tags(meta)},
        'status': {'privacyStatus': privacy, 'selfDeclaredMadeForKids': False}},
        media_body=MediaFileUpload(str(video), mimetype='video/mp4', resumable=True)).execute(num_retries=0)['id']


def publish_ready(yt, state, config, animal):
    """Direct mode: upload the finished clip with the owner's privacy (public) once the posting rules allow."""
    import scheduled_clips as sc
    import youtube_rules
    ready = animal['ready']
    video = Path(ready['file'])
    if not video.is_file():
        animal.pop('ready')
        sc.save(sc.WORK / 'state.json', state)
        return {'status': 'dropped', 'reason': 'finished clip file is missing'}
    try:
        youtube_rules.check(ready['source'], ready['title'], state, config, ROOT)
    except youtube_rules.RuleHold as hold:
        if hold.kind == 'spacing':
            sc.progress(state, 'queued', 'Finished animal Short waits for its slot; ' + str(hold))
            return {'status': 'held_clip_waiting', 'until': hold.wait_until}
        animal.pop('ready')
        sc.progress(state, 'queued', f'Finished clip dropped: {hold}')
        return {'status': 'dropped', 'reason': str(hold)}
    meta = sc.read(video.parent / 'metadata.json', {})
    privacy = sc.setting(config, 'privacy')
    record = {'operation': uuid.uuid4().hex, 'status': 'pending', 'started_at': sc.now(), 'file': str(video),
              'sha256': ready['sha256'], 'source': ready['source'], 'title': ready['title']}
    state.setdefault('uploads', []).append(record)
    animal.pop('ready')
    sc.save(sc.WORK / 'state.json', state)
    if settings(config)['youtube_mode'] != 'raw':
        return publish_social(record, state, ready)
    sc.progress(state, 'uploading', f'Uploading "{ready["title"]}" ({privacy})')
    try:
        video_id = insert(yt, video, meta, privacy)
    except Exception as exc:
        from googleapiclient.errors import HttpError
        rejected = isinstance(exc, HttpError) and 400 <= exc.resp.status < 500 and exc.resp.status != 408
        record['status'] = 'rejected' if rejected else 'uncertain'
        sc.save(sc.WORK / 'state.json', state)
        if rejected:
            raise RuntimeError(f'YouTube rejected upload (HTTP {exc.resp.status})') from None
        raise RuntimeError('Upload response uncertain. Publishing held to prevent duplicates; reconcile channel uploads.') from None
    record.update(status='uploaded', video_id=video_id, finished_at=sc.now(), requested_privacy=privacy)
    state['last_upload_at'] = state['last_youtube_upload_at'] = time.time()
    sc.save(sc.WORK / 'state.json', state)
    if privacy == 'public':
        crosspost_facebook(record, state)
    sc.progress(state, 'published', f"Published \"{ready['title']}\" (credit: {ready['source']['channel']})")
    return {'status': 'published', 'video_id': video_id, 'facebook': (record.get('facebook') or {}).get('status'),
                'instagram': (record.get('instagram') or {}).get('status')}


def publish_social(record, state, ready):
    """youtube_mode 'edited': the clip goes to the Facebook Page and Instagram only. YouTube gets it later inside a
    Top 3 cut (youtube_cuts.py). The record is 'facebook_published' when either platform took it."""
    import scheduled_clips as sc
    sc.progress(state, 'uploading', f'Posting "{ready["title"]}" to Facebook and Instagram')
    record['finished_at'] = sc.now()
    crosspost_facebook(record, state)
    posted = [p for p in ('facebook', 'instagram') if (record.get(p) or {}).get('status') == 'published']
    record['status'] = 'facebook_published' if posted else 'social_failed'
    record['youtube'] = {'status': 'skipped', 'reason': 'edited mode: goes to YouTube inside a Top 3 cut'}
    if posted:
        state['last_upload_at'] = time.time()
    sc.save(sc.WORK / 'state.json', state)
    sc.progress(state, 'published' if posted else 'queued',
                f"Posted \"{ready['title']}\" to {' and '.join(p.capitalize() for p in posted)}" if posted
                else f"Facebook and Instagram both refused \"{ready['title']}\"")
    return {'status': 'social_published' if posted else 'social_failed',
            'facebook': (record.get('facebook') or {}).get('status'),
            'instagram': (record.get('instagram') or {}).get('status')}


def upload_private(yt, video, meta, digest, state, animal, c):
    import scheduled_clips as sc
    from googleapiclient.http import MediaFileUpload
    held = {'operation': uuid.uuid4().hex, 'status': 'pending', 'started_at': sc.now(), 'file': str(video),
            'sha256': digest, 'source': meta['source'], 'title': meta['title'][:100]}
    animal['held'] = held
    animal['used'].append(c['id'])
    sc.save(sc.WORK / 'state.json', state)
    sc.progress(state, 'uploading', 'Uploading privately for YouTube\'s copyright check')
    try:
        result = yt.videos().insert(part='snippet,status', body={
            'snippet': {'title': meta['title'][:100], 'description': current_description(meta), **upload_tags(meta)},
            'status': {'privacyStatus': 'private', 'selfDeclaredMadeForKids': False}},
            media_body=MediaFileUpload(str(video), mimetype='video/mp4', resumable=True)).execute(num_retries=0)
    except Exception as exc:
        from googleapiclient.errors import HttpError
        if isinstance(exc, HttpError) and 400 <= exc.resp.status < 500 and exc.resp.status != 408:
            animal.pop('held')
            sc.save(sc.WORK / 'state.json', state)
            raise RuntimeError(f'YouTube rejected upload (HTTP {exc.resp.status})') from None
        held['status'] = 'uncertain'
        sc.save(sc.WORK / 'state.json', state)
        raise RuntimeError('Upload response uncertain; animal posting held to prevent duplicates') from None
    held.update(status='checking', video_id=result['id'], uploaded_at=time.time())
    sc.save(sc.WORK / 'state.json', state)
    sc.progress(state, 'checking', f"Uploaded privately; publishing after the copyright check (credit: {c['channel']})")
    return {'status': 'uploaded_private', 'video_id': result['id'], 'source': c['url']}
