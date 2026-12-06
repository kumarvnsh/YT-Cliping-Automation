from pathlib import Path
import unittest

import animal_shorts as a
import youtube_rules


def video(vid, views, seconds='PT20S', channel='C1', kids=False):
    return {'id': vid, 'snippet': {'title': 't ' + vid, 'channelId': channel, 'channelTitle': 'Chan ' + vid},
            'contentDetails': {'duration': seconds}, 'statistics': {'viewCount': str(views)},
            'status': {'madeForKids': kids}}


SOURCE = {'title': 'funny animal video', 'description': '', 'tags': [], 'channel': 'The Living Planet',
          'url': 'https://www.youtube.com/shorts/dioC4sSuJUE'}


class Rank(unittest.TestCase):
    def test_most_views_first_and_filters(self):
        cfg = a.settings({})
        items = [video('a', 2_000_000), video('b', 55_000_000), video('c', 500), video('d', 9_000_000, 'PT3M'),
                 video('e', 9_000_000, channel='OWN'), video('f', 9_000_000, kids=True), video('g', 9_000_000)]
        ranked = a.rank(items, used={'g'}, own_channel='OWN', cfg=cfg)
        self.assertEqual([c['id'] for c in ranked], ['b', 'a'])
        self.assertEqual(ranked[0]['url'], 'https://www.youtube.com/shorts/b')

    def test_big_and_skipped_channels_are_left_out(self):
        cfg = {**a.settings({}), 'skip_channels': ['Chan b']}
        items = [video('a', 2_000_000, channel='BIG'), video('b', 3_000_000), video('c', 4_000_000)]
        ranked = a.rank(items, set(), 'OWN', cfg, subscribers={'BIG': 300_000_000})
        self.assertEqual([c['id'] for c in ranked], ['c'])

    def test_query_plan_uses_every_query_each_round_then_changes_window_and_order(self):
        cfg = {'queries': ['x', 'y', 'z'], 'windows_days': [0, 7], 'search_orders': ['viewCount', 'relevance']}
        plans = [a.query_plan(cfg, n) for n in range(6)]
        self.assertEqual(sorted(q for q, _, _ in plans[:3]), ['x', 'y', 'z'])
        self.assertEqual(sorted(q for q, _, _ in plans[3:]), ['x', 'y', 'z'])
        self.assertEqual({d for _, d, _ in plans[:3]}, {0})
        self.assertEqual({d for _, d, _ in plans[3:]}, {7})
        self.assertEqual({o for _, _, o in plans}, {'viewCount', 'relevance'})

    def test_well_liked_clip_beats_a_bigger_one_nobody_liked(self):
        cfg = a.settings({})
        liked, farm = video('liked', 3_000_000), video('farm', 9_000_000)
        liked['statistics']['likeCount'] = '150000'   # 5 %
        farm['statistics']['likeCount'] = '120000'    # 1.3 %
        self.assertEqual([c['id'] for c in a.rank([farm, liked], set(), 'OWN', cfg)], ['liked', 'farm'])

    def test_low_like_share_and_recycled_formats_are_skipped(self):
        cfg = a.settings({})
        dead = video('dead', 9_000_000); dead['statistics']['likeCount'] = '20000'   # 0.2 %
        tier = video('tier', 9_000_000); tier['snippet']['title'] = 'Cat Tier List: Funniest Pranks'
        hidden = video('hidden', 2_000_000)  # likes hidden: not judged on them
        self.assertEqual([c['id'] for c in a.rank([dead, tier, hidden], set(), 'OWN', cfg)], ['hidden'])

    def test_recent_creators_are_rested(self):
        cfg = a.settings({})
        state = {'uploads': [{'status': 'uploaded', 'source': {'game': 'animals', 'channel': 'Chan a',
                                                               'channel_id': 'CA'}}]}
        avoid = a.recent_channels(state, cfg['recent_channel_gap'])
        items = [video('a', 9_000_000, channel='CA'), video('b', 2_000_000, channel='CB')]
        self.assertEqual([c['id'] for c in a.rank(items, set(), 'OWN', cfg, avoid_channels=avoid)], ['b'])


class Animals(unittest.TestCase):
    def test_clip_must_show_an_animal_when_the_vision_model_saw_it(self):
        self.assertTrue(a.shows_animals('Two puppies tumble off a couch.'))
        self.assertTrue(a.shows_animals('A buffalo charges and men run.'))
        self.assertTrue(a.shows_animals(''))  # vision model unavailable: do not block
        self.assertFalse(a.shows_animals('A stick figure falls through a rainbow maze in a block game.'))

    def test_cartoon_and_ai_clips_are_refused_even_with_an_animal_in_them(self):
        # The 27 Nov Facebook post: an AI cartoon cat spilling gems passed because "cat" is an animal word.
        cartoon = {'seen': 'An orange cat crashes a bike and gems spill on a colourful street.', 'footage': 'cartoon'}
        self.assertIn('cartoon', a.real_footage(cartoon))
        self.assertIn('ai', a.real_footage({**cartoon, 'footage': 'ai'}))
        self.assertIn('animated', a.real_footage({'seen': 'An animated orange cat falls off a bike.', 'footage': ''}))
        self.assertIsNone(a.real_footage({'seen': 'Two puppies tumble off a couch.', 'footage': 'real'}))
        self.assertIsNone(a.real_footage({'seen': '', 'footage': ''}))  # vision model unavailable: do not block
        self.assertIn('no animals', a.real_footage({'seen': 'A car slides on ice.', 'footage': 'real'}))
        # 27 Nov reference: a man rings the bell on a giant grass cat; no living animal at all.
        giant = {'seen': 'A man rings a bell on the collar of a giant topiary cat statue.', 'footage': ''}
        self.assertIn('statue', a.real_footage(giant))
        self.assertIn('object', a.real_footage({**giant, 'seen': 'A man taps a huge green cat.', 'footage': 'object'}))

    def test_sources_that_call_themselves_ai_or_cartoon_are_skipped_before_download(self):
        cfg = a.settings({})
        ai = video('ai', 9_000_000); ai['snippet']['tags'] = ['funny cat', 'AI video']
        toon = video('toon', 9_000_000); toon['snippet']['description'] = 'Cute cat animation #pixar #cartoon'
        real = video('real', 2_000_000); real['snippet']['title'] = 'My cat said no (rain day)'
        self.assertEqual([c['id'] for c in a.rank([ai, toon, real], set(), 'OWN', cfg)], ['real'])
        self.assertEqual(a.synthetic_words('Cat zoomies', 'filmed on my phone', ['cats']), [])
        self.assertEqual(a.synthetic_words('He touched the bell', '', ['giant cat statue']), ['statue'])

    def test_clips_with_a_watermark_or_another_channels_name_are_refused(self):
        # Owner, 28 Nov: skip videos with a watermark or a different channel's name on them.
        clean = {'seen': 'Two puppies tumble off a couch.', 'footage': 'real', 'watermark': False, 'marks': ''}
        self.assertIsNone(a.clean_frame(clean))
        self.assertIsNone(a.clean_frame({**clean, 'marks': 'none'}))
        self.assertIsNone(a.clean_frame({'seen': '', 'footage': ''}))  # vision model unavailable: do not block
        self.assertIn('watermark', a.clean_frame({**clean, 'watermark': True, 'marks': 'TikTok'}))
        self.assertIsNotNone(a.clean_frame({**clean, 'marks': '@funnypaws.daily'}))
        self.assertIsNotNone(a.clean_frame({**clean, 'marks': 'petclips.com'}))
        self.assertIsNotNone(a.clean_frame({**clean, 'seen': 'A cat falls off a sofa while a TikTok logo floats.'}))
        # 28 Nov Facebook post: "Sorry Mom, I didn't mean to hurt Julie" was burned in by the first uploader.
        self.assertIn('caption', a.clean_frame({**clean, 'caption': True, 'marks': 'Sorry Mom, I didnt mean to'}))
        self.assertTrue(a._yes('true') and a._yes(True) and not a._yes('false') and not a._yes(None))

    def test_credit_mode_lets_a_creators_own_caption_through(self):
        # 29 Nov: the strict caption rule refused every clip for 12 h. In 'credit' mode only text that credits
        # someone is refused; a handle is still caught as a watermark.
        clean = {'seen': 'A toddler chats with a beagle.', 'footage': 'real', 'watermark': False, 'marks': ''}
        own = {**clean, 'caption': True, 'marks': 'Morning conversation between my todler and my doggo'}
        self.assertIsNotNone(a.clean_frame(own))
        self.assertIsNone(a.clean_frame(own, 'credit'))
        self.assertIsNotNone(a.clean_frame({**clean, 'caption': True, 'marks': '@KEVINYAAP'}, 'credit'))
        self.assertIsNotNone(a.clean_frame({**clean, 'caption': True, 'marks': 'Follow for more'}, 'credit'))

    def test_rank_counts_why_results_were_skipped(self):
        cfg = a.settings({})
        drops = {}
        small, used = video('small', 20_000), video('used', 5_000_000)
        self.assertEqual(a.rank([small, used], {'used'}, 'OWN', cfg, drops=drops), [])
        self.assertEqual(drops, {'under min views': 1, 'already used': 1})

    def test_sources_reposted_from_tiktok_or_another_creator_are_skipped_before_download(self):
        cfg = a.settings({})
        tok = video('tok', 9_000_000); tok['snippet']['tags'] = ['funny cat', 'tiktok']
        cr = video('cr', 8_000_000); cr['snippet']['description'] = 'Credit to @kittyfails, DM for removal'
        real = video('real', 2_000_000); real['snippet']['description'] = 'My cat Milo, filmed at home'
        self.assertEqual([c['id'] for c in a.rank([tok, cr, real], set(), 'OWN', cfg)], ['real'])
        self.assertEqual(a.repost_words('Cat zoomies', 'filmed on my phone', ['cats']), [])

    def test_searches_lean_on_kids_and_pets(self):
        queries = a.settings({})['queries']
        self.assertGreaterEqual(sum(any(k in q for k in ('kid', 'baby', 'toddler')) for q in queries), 10)
        # Owner, 29 Nov: any funny or smart animal, wild and farm ones too. Calming-only searches were dropped
        # the same day because every clip now has to be funny.
        self.assertTrue(any('smart' in q for q in queries) and not any('calming' in q for q in queries))


class Framing(unittest.TestCase):
    def test_vertical_source_fills_the_screen_without_a_crop(self):
        self.assertEqual(a.fill_filter(1080, 1920), 'scale=1080:1920:flags=lanczos')

    def test_landscape_source_is_cropped_to_9_16_around_the_action(self):
        self.assertEqual(a.fill_filter(1920, 1080, 0.5), 'crop=606:1080:656:0,scale=1080:1920:flags=lanczos')
        self.assertEqual(a.fill_filter(1920, 1080, 0.0), 'crop=606:1080:0:0,scale=1080:1920:flags=lanczos')
        self.assertEqual(a.fill_filter(1920, 1080, 1.0), 'crop=606:1080:1314:0,scale=1080:1920:flags=lanczos')

    def test_subject_center_follows_the_motion_and_defaults_to_the_middle(self):
        keep = 0.3
        right = [0] * 70 + [10] * 20 + [0] * 6
        self.assertGreater(a.subject_center(right, keep), 0.75)
        self.assertEqual(a.subject_center([0] * 96, keep), 0.5)
        self.assertEqual(a.subject_center([], keep), 0.5)
        self.assertAlmostEqual(a.subject_center([1] * 96, keep), 0.5, delta=0.02)  # evenly busy: stay centered


class LongForm(unittest.TestCase):
    def test_long_compilations_use_watch_urls_and_their_own_view_floor(self):
        cfg = a.settings({})
        items = [video('a', 600_000, 'PT12M'), video('b', 100_000, 'PT12M'), video('c', 9_000_000, 'PT30S')]
        ranked = a.rank(items, set(), 'OWN', cfg, long=True)
        self.assertEqual([c['id'] for c in ranked], ['a'])
        self.assertEqual(ranked[0]['url'], 'https://www.youtube.com/watch?v=a')

    def test_replay_peak_finds_the_most_replayed_moment_and_skips_the_intro(self):
        heat = [{'start_time': t, 'end_time': t + 10, 'value': 1.0 if 300 <= t < 330 else 0.1} for t in range(0, 600, 10)]
        self.assertEqual(a.replay_peak(heat, 600), 315)
        heat[0]['value'] = 5.0  # everyone watches the opening; that is not the punchline
        self.assertEqual(a.replay_peak(heat, 600), 315)
        self.assertIsNone(a.replay_peak([], 600))

    def test_the_cut_is_the_one_compilation_clip_that_holds_the_punchline(self):
        # cuts at 4, 12.5, 21 and 27; the replayed fall is at 18: post 12.5 to 21, its own setup and reaction
        self.assertEqual(a.punchline_span([4, 12.5, 21, 27], 18, 34), (12.5, 21))
        # the reaction runs on: the cut 0.8 s after the peak is skipped so the payoff is not chopped
        self.assertEqual(a.punchline_span([4, 12.5, 18.8, 27], 18, 34), (12.5, 27))
        # a 3 s clip borrows the next one so the post is never a blink
        self.assertEqual(a.punchline_span([10, 11, 13, 20], 10.5, 34), (10, 20))
        # one continuous 90 s shot: capped at 60 s (owner: max 1 min) with the peak three quarters in
        self.assertEqual(a.punchline_span([], 70, 90), (25, 85))
        self.assertEqual(a.punchline_span([], 70, 90, clip=30), (47.5, 77.5))

    def test_shorts_are_posted_whole_and_long_cuts_stay_under_a_minute(self):
        cfg = a.settings({})
        self.assertEqual(cfg['long_form_every'], 3)
        self.assertLessEqual(cfg['long_clip_seconds'], 60)
        self.assertGreaterEqual(a.MAX_SECONDS, 60)  # a 60 s Short is not trimmed to 59


class Funny(unittest.TestCase):
    cfg = a.settings({})

    @staticmethod
    def comments(*texts):
        class Call:
            def __init__(self, items):
                self.items = items

            def execute(self):
                return {'items': self.items}

        class Threads:
            def list(self, **kw):
                return Call([{'snippet': {'topLevelComment': {'snippet': {'textDisplay': t}}}} for t in texts])

        class YT:
            def commentThreads(self):
                return Threads()
        return YT()

    def test_laughs_reads_laughing_comments_not_cute_ones(self):
        for t in ['😂😂😂', 'Superman cat lol', 'So funny!', 'LMAOOO', 'hahaha the face', 'bro what 💀',
                  'Haha the baby\'s face', 'That serious face is hilarious!']:
            self.assertTrue(a.laughs(t), t)
        for t in ['So cute ❤', 'so cute I can\'t 😭😭', 'beautiful baby', 'I want this dog', 'Que lindo',
                  'Hello', 'solo trip', 'Dead cute']:
            self.assertFalse(a.laughs(t), t)

    def test_laugh_signal_counts_the_top_comments(self):
        yt = self.comments('😂😂', 'So cute', 'lol', 'nice', '')
        self.assertEqual(a.laugh_signal(yt, 'x'), {'comments': 4, 'laughing': 2, 'share': 0.5})
        self.assertIsNone(a.laugh_signal(object(), 'x'))  # comments off or API error: no signal
        self.assertIsNone(a.laugh_signal(self.comments(), 'x'))

    def test_a_cute_clip_with_no_laughs_is_skipped_before_download(self):
        cute = {'comments': 30, 'laughing': 1, 'share': 0.033}
        self.assertIn('not funny', a.no_laughs(cute, self.cfg))
        self.assertIsNone(a.no_laughs({'comments': 5, 'laughing': 0, 'share': 0.0}, self.cfg))  # too few to say
        self.assertIsNone(a.no_laughs(None, self.cfg))

    def test_every_clip_must_be_funny_babies_and_animals_too(self):
        # 29 Nov: a newborn photoshoot and an egg-obsessed pet both got posted because only people had to be funny
        photoshoot = {'seen': 'A newborn baby sleeps wrapped in a blanket during a photoshoot.', 'footage': 'real',
                      'funny_score': 1}
        self.assertIsNone(a.real_footage(photoshoot))  # real footage, fine on that count
        self.assertIn('not funny enough', a.funny_problem(photoshoot, {'comments': 25, 'laughing': 1, 'share': 0.04}, self.cfg))
        self.assertIn('not funny enough', a.funny_problem(photoshoot, None, self.cfg))
        egg = {'seen': 'A small dog sniffs and licks an egg on the floor.', 'footage': 'real', 'funny_score': 4}
        self.assertIn('not funny enough', a.funny_problem(egg, {'comments': 20, 'laughing': 2, 'share': 0.1}, self.cfg))

    def test_a_clearly_funny_clip_passes_on_either_signal(self):
        fall = {'seen': 'A panda swings on a rope swing and flips off it into the grass.', 'footage': 'real',
                'funny_score': 8}
        self.assertIsNone(a.funny_problem(fall, None, self.cfg))  # comments off: the vision score is enough
        self.assertIsNone(a.funny_problem(fall, {'comments': 40, 'laughing': 10, 'share': 0.25}, self.cfg))
        # the owner's reference clips: about a quarter of the top comments laugh
        baby = {'seen': 'A baby pouts at her dad eating samosas.', 'footage': 'real', 'funny_score': 5}
        self.assertIsNone(a.funny_problem(baby, {'comments': 33, 'laughing': 7, 'share': 0.21}, self.cfg))
        # the model scores low but the comments are all laughing: the crowd wins
        self.assertIsNone(a.funny_problem({**fall, 'funny_score': 3}, {'comments': 40, 'laughing': 30, 'share': 0.75}, self.cfg))
        # the model loves it but nobody in a big comment section laughs: refused
        self.assertIn('not funny', a.funny_problem(fall, {'comments': 40, 'laughing': 1, 'share': 0.025}, self.cfg))
        # no vision and no comments: no post
        self.assertIn('not funny', a.funny_problem({'seen': '', 'footage': '', 'funny_score': None}, None, self.cfg))

    def test_score_parsing(self):
        self.assertEqual(a._score('7/10'), 7.0)
        self.assertEqual(a._score(12), 10.0)
        self.assertIsNone(a._score(None))
        self.assertIsNone(a._score('high'))


class Twist(unittest.TestCase):
    good = {'title': 'This little guy discovered gravity the hard way', 'hook': 'He did NOT see that coming',
            'hashtags': ['#funnycats', 'cats']}

    def test_clean_twist_and_no_credit_in_description(self):
        twist = a.write_twist(SOURCE, ask=lambda _p: dict(self.good))
        self.assertEqual(twist['hashtags'], ['#funnycats', '#cats'])
        text = a.description(SOURCE, twist)
        self.assertEqual(text, self.good['hook'] + '\n\n#funnyanimals #funnycats #cats #shorts')
        self.assertNotIn('The Living Planet', text)
        self.assertNotIn('Credit', text)
        from public_metadata import description as clean
        self.assertEqual(clean(text), text)

    def test_queued_clip_cut_with_the_old_credit_goes_out_without_it(self):
        old = {'description': 'hook\n\n#shorts\n.\n\nCredit: The Living Planet', 'source': SOURCE,
               'twist': {'hook': 'hook', 'hashtags': ['#cats']}}
        self.assertEqual(a.current_description(old), 'hook\n\n#funnyanimals #cats #shorts')
        self.assertEqual(a.current_description({'description': 'plain'}), 'plain')

    def test_copied_title_or_missing_parts_are_redrafted(self):
        drafts = iter([{**self.good, 'title': 'Funny Animal Video'}, {**self.good, 'hook': ''}, self.good])
        self.assertEqual(a.write_twist(SOURCE, ask=lambda _p: next(drafts))['title'], self.good['title'])
        with self.assertRaises(RuntimeError):
            a.write_twist(SOURCE, ask=lambda _p: {'title': 'funny animal video'})

    def test_titles_stay_broad_and_never_name_the_species(self):
        drafts = iter([{**self.good, 'title': 'Goat headbutts the farmer 😭'},
                       {**self.good, 'title': 'Two puppies vs one sock'},
                       {**self.good, 'title': 'Ragebaiting pets be like 😭'}])
        self.assertEqual(a.write_twist(SOURCE, ask=lambda _p: next(drafts))['title'], 'Ragebaiting pets be like 😭')
        self.assertEqual(a.too_specific('My CATS and the dog'), ['cats', 'dog'])
        self.assertEqual(a.too_specific('Animals that chose chaos today'), [])
        self.assertIn('NEVER the species', a.twist_prompt(SOURCE))

    def test_recent_titles_are_shown_and_rule_refusals_are_redrafted(self):
        prompts, drafts = [], iter([{**self.good, 'title': 'Funny animal clips 😂'}, dict(self.good)])
        def ask(prompt):
            prompts.append(prompt)
            return next(drafts)
        def check(title):  # the real upload rule: broad words alone do not say anything
            return youtube_rules.title_problem(title, SOURCE, {}, {}, Path('/nonexistent'))
        twist = a.write_twist(SOURCE, ask=ask, avoid=['Pets were NOT having it today'], check=check)
        self.assertEqual(twist['title'], self.good['title'])
        self.assertIn('- Pets were NOT having it today', prompts[0])

    def test_refused_titles_are_fed_back_so_the_writer_changes_its_words(self):
        # 27 Nov run: every draft was "This little guy chose chaos" + a new emoji, so all five clips failed.
        recent = 'This little guy chose chaos 🐾'
        prompts = []
        def ask(prompt):
            prompts.append(prompt)
            return {**self.good, 'title': 'This little guy chose chaos 😂' if len(prompts) < 3 else self.good['title']}
        def check(title):  # what the duplicate-title rule said on the laptop
            return f'title "{title}" repeats the recent title "{recent}"' if 'chose chaos' in title else None
        self.assertEqual(a.write_twist(SOURCE, ask=ask, check=check)['title'], self.good['title'])
        self.assertNotIn('REFUSED', prompts[0])
        self.assertIn('- This little guy chose chaos 😂', prompts[1])
        self.assertNotIn('chose violence', ''.join(prompts))

    def test_writer_failure_is_its_own_error_so_the_clip_is_not_burned(self):
        with self.assertRaises(a.TwistFailed):
            a.write_twist(SOURCE, ask=lambda _p: {'title': 'funny animal video'})

    def test_overlay_is_one_bottom_center_line_for_the_first_seconds(self):
        twist = a.clean_twist(self.good, SOURCE)
        ass = a.overlay_ass(twist, duration=8.0, caption_seconds=5)
        self.assertEqual(ass.count('Dialogue:'), 1)
        self.assertIn('0:00:00.00,0:00:05.00,Hook', ass)
        self.assertIn('He did NOT see that coming', ass)
        style = next(line for line in ass.splitlines() if line.startswith('Style: Hook'))
        self.assertEqual(style.split(',')[18], '2')  # bottom center
        self.assertIsNone(a.overlay_ass(twist, duration=8.0, caption_seconds=0))
        self.assertNotIn('voice_line', a.twist_prompt(SOURCE))

    def test_our_line_moves_off_the_creators_own_text(self):
        twist = a.clean_twist(self.good, SOURCE)

        def align(place):
            ass = a.overlay_ass(twist, 8.0, 5, place)
            return ass and next(l for l in ass.splitlines() if l.startswith('Style: Hook')).split(',')[18]
        look = {'caption': True}
        self.assertEqual(a.hook_place({'caption': False, 'caption_where': set()}), 'bottom')
        self.assertEqual(a.hook_place({**look, 'caption_where': a.text_spots('bottom')}), 'top')
        self.assertEqual(a.hook_place({**look, 'caption_where': a.text_spots('top')}), 'bottom')
        self.assertEqual(a.hook_place({**look, 'caption_where': a.text_spots('middle')}), 'bottom')
        self.assertIsNone(a.hook_place({**look, 'caption_where': a.text_spots('top and bottom')}))
        self.assertIsNone(a.hook_place({**look, 'caption_where': a.text_spots('')}))  # cannot tell: no line
        self.assertEqual(align('top'), '8')
        self.assertEqual(align('bottom'), '2')
        self.assertIsNone(a.overlay_ass(twist, 8.0, 5, None))


class Facebook(unittest.TestCase):
    def test_published_short_is_cross_posted_with_its_description(self):
        import json, tempfile
        from unittest.mock import patch
        import facebook_shotsnip, instagram_shotsnip, scheduled_clips
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp) / 'run'; folder.mkdir()
            (folder / 'short.mp4').write_bytes(b'0')
            (folder / 'metadata.json').write_text(json.dumps({'description': 'Credit: X - url'}))
            record, calls = {'file': str(folder / 'short.mp4'), 'title': 'Cat chaos', 'video_id': 'yt1'}, []
            def fake(rec, video, title, description, root):
                calls.append((title, description)); rec['facebook'] = {'status': 'published', 'reel_id': 'r1'}
            # Instagram is mocked too: the real one would reach GitHub and Meta from a unit test.
            with patch.object(facebook_shotsnip, 'crosspost', fake),                     patch.object(instagram_shotsnip, 'crosspost', lambda *a, **k: None),                     patch.object(scheduled_clips, 'WORK', Path(tmp)):
                result = a.crosspost_facebook(record, {'uploads': [record]})
            self.assertEqual(calls, [('Cat chaos', 'Credit: X - url')])
            self.assertEqual(result['reel_id'], 'r1')
            self.assertEqual(json.loads((folder / 'metadata.json').read_text())['facebook']['reel_id'], 'r1')


class DirectPublish(unittest.TestCase):
    def run_ready(self, hold=None, mode='raw'):
        import json, tempfile
        from unittest.mock import patch
        import scheduled_clips, youtube_rules
        tmp = tempfile.mkdtemp()
        folder = Path(tmp) / 'run'; folder.mkdir()
        (folder / 'short.mp4').write_bytes(b'0')
        (folder / 'metadata.json').write_text(json.dumps({'title': 'Cat chaos', 'description': 'Credit: X - url'}))
        animal = {'ready': {'file': str(folder / 'short.mp4'), 'sha256': 'h', 'source': {'channel': 'X'},
                            'title': 'Cat chaos'}}
        state, posted, privacies = {'uploads': [], 'animal': animal}, [], []
        def check(*_a, **_k):
            if hold: raise hold
        def fake_insert(_yt, _video, _meta, privacy):
            privacies.append(privacy); return 'yt9'
        with patch.object(scheduled_clips, 'WORK', Path(tmp)), patch.object(scheduled_clips, 'progress', lambda *a: None),                 patch.object(youtube_rules, 'check', check), patch.object(a, 'insert', fake_insert),                 patch.object(a, 'crosspost_facebook', lambda rec, st: posted.append(rec.get('video_id')) or
                             rec.update(facebook={'status': 'published'}, instagram={'status': 'error'})):
            result = a.publish_ready(None, state, {'privacy': 'public', 'animal_shorts': {'youtube_mode': mode}}, animal)
        return result, state, posted, privacies

    def test_finished_clip_goes_straight_to_public_and_facebook(self):
        result, state, posted, privacies = self.run_ready()
        self.assertEqual((result['status'], privacies, posted), ('published', ['public'], ['yt9']))
        self.assertEqual(state['uploads'][0]['status'], 'uploaded')
        self.assertNotIn('ready', state['animal'])

    def test_edited_mode_posts_to_facebook_and_instagram_only(self):
        result, state, posted, privacies = self.run_ready(mode='edited')
        self.assertEqual((result['status'], privacies, posted), ('social_published', [], [None]))
        row = state['uploads'][0]
        self.assertEqual((row['status'], row['youtube']['status']), ('facebook_published', 'skipped'))
        self.assertNotIn('video_id', row)

    def test_edited_is_the_default(self):
        self.assertEqual(a.settings({})['youtube_mode'], 'edited')

    def test_spacing_keeps_the_clip_waiting_without_uploading(self):
        import youtube_rules
        result, state, posted, privacies = self.run_ready(youtube_rules.RuleHold('wait', 'spacing', wait_until=5))
        self.assertEqual((result['status'], privacies, state['uploads']), ('held_clip_waiting', [], []))
        self.assertIn('ready', state['animal'])


class Gate(unittest.TestCase):
    def test_bot_checks_and_rate_limits_are_recognised(self):
        self.assertTrue(a.youtube_blocked(RuntimeError("Sign in to confirm you’re not a bot")))
        self.assertTrue(a.youtube_blocked(RuntimeError('HTTP Error 429: Too Many Requests')))
        self.assertFalse(a.youtube_blocked(RuntimeError('Render failed: bad filter')))

    def test_verdicts(self):
        self.assertEqual(a.verdict(None), 'blocked')
        self.assertEqual(a.verdict({'status': {'uploadStatus': 'rejected', 'rejectionReason': 'claim'}}), 'blocked')
        self.assertEqual(a.verdict({'status': {'uploadStatus': 'processed'},
                                    'contentDetails': {'regionRestriction': {'blocked': ['US']}}}), 'blocked')
        self.assertEqual(a.verdict({'status': {'uploadStatus': 'uploaded'}}), 'waiting')
        self.assertEqual(a.verdict({'status': {'uploadStatus': 'processed'}, 'contentDetails': {}}), 'clean')


if __name__ == '__main__':
    unittest.main()


class EmptyCycle(unittest.TestCase):
    def run_cycle(self, animal, found=()):
        import tempfile, time
        from unittest.mock import patch
        import scheduled_clips
        tmp = tempfile.mkdtemp()
        state = {'uploads': [], 'animal': animal}
        def fake_discover(*_a, drops=None, **_k):
            drops['under min views'] = 12
            return 'funny cats', list(found)
        with patch.object(scheduled_clips, 'WORK', Path(tmp)), patch.object(scheduled_clips, 'progress', lambda *a: None), \
                patch.object(scheduled_clips, 'read', lambda *a: {}), \
                patch.object(youtube_rules, 'spacing_wait', lambda *a: None), \
                patch.object(a, 'footage_library', lambda st: None), patch.object(a, 'discover', fake_discover):
            return a.cycle(state, {'scan_minutes': 240}, yt=object()), state

    def test_an_empty_cycle_searches_again_after_20_minutes_not_4_hours(self):
        import time
        base = {'used': [], 'hashes': [], 'cycles': 5, 'last_cycle_at': time.time() - 30 * 60}
        result, _ = self.run_cycle(dict(base))
        self.assertEqual(result['status'], 'cycle_not_due')  # a normal cycle still waits the full 4 h
        result, state = self.run_cycle({**base, 'empty_since': time.time() - 3600})
        self.assertEqual(result['status'], 'no_quality_clip')
        self.assertIn('under min views 12', result['errors'][-1])
        self.assertEqual(state['animal']['refusals'][-1]['query'], 'funny cats')
        self.assertIn('empty_since', state['animal'])


class Babies(unittest.TestCase):
    def test_a_real_baby_clip_passes_without_an_animal(self):
        baby = {'seen': 'A toddler tastes a lemon and makes a sour face.', 'footage': 'real'}
        self.assertIsNone(a.real_footage(baby))
        self.assertTrue(a.is_baby_clip(baby['seen']))
        self.assertEqual(a.upload_tags(baby)['categoryId'], a.BABY_CATEGORY)
        self.assertIn('ai', a.real_footage({**baby, 'footage': 'ai'}))

    def test_an_older_kid_or_adult_with_nothing_funny_is_still_refused(self):
        self.assertIn('no animals', a.real_footage({'seen': 'A young boy waves at a yellow school bus.', 'footage': 'real'}))

    def test_baby_with_a_dog_stays_an_animal_clip(self):
        seen = 'A baby giggles while a dog licks her face.'
        self.assertFalse(a.is_baby_clip(seen))
        self.assertEqual(a.upload_tags({'seen': seen})['categoryId'], a.CATEGORY)
        self.assertIn('#funnybaby', a.description({'seen': 'A baby laughs at bubbles.'}, {'hook': 'Wait', 'hashtags': []}))

    def test_baby_searches_are_in_the_mix(self):
        queries = a.settings({})['kid_queries']
        self.assertGreaterEqual(sum('baby' in q or 'toddler' in q for q in queries), 12)


class KidsAndFails(unittest.TestCase):
    def test_animals_kids_and_fails_take_equal_turns(self):
        cfg = a.settings({})
        groups = [a.search_plan(cfg, n)[0] for n in range(30)]
        self.assertEqual({g: groups.count(g) for g in set(groups)}, {'animals': 10, 'kids': 10, 'fails': 10})
        self.assertNotEqual(groups[0], groups[1])  # spread out, not ten animal searches in a row

    def test_each_group_uses_every_one_of_its_queries_before_repeating(self):
        cfg = a.settings({})
        fails = [q for g, q, _, _ in (a.search_plan(cfg, n) for n in range(3 * len(cfg['fail_queries']))) if g == 'fails']
        self.assertEqual(sorted(fails), sorted(cfg['fail_queries']))

    def test_mix_is_configurable_and_a_flat_config_stays_all_animals(self):
        cfg = {**a.settings({}), 'query_mix': {'animals': 3, 'kids': 1, 'fails': 1}}
        self.assertEqual(sorted(a.mix_sequence(cfg)), ['animals'] * 3 + ['fails', 'kids'])
        self.assertEqual(a.mix_sequence({**cfg, 'query_mix': {'animals': 1, 'fails': 0}}), ['animals'])
        self.assertEqual(a.mix_sequence({'queries': ['x']}), ['animals'])

    def test_a_funny_fail_passes_and_ordinary_people_footage_does_not(self):
        fail = {'seen': 'A man tries to jump over a fence, trips and lands in the mud.', 'footage': 'real', 'funny': True}
        self.assertIsNone(a.real_footage(fail))
        self.assertEqual(a.clip_kind(fail['seen']), 'fail')
        self.assertEqual(a.upload_tags(fail)['categoryId'], a.BABY_CATEGORY)
        self.assertIn('#funnyfails', a.description(fail, {'hook': 'Wait', 'hashtags': []}))
        self.assertIn('no clear funny moment', a.real_footage({**fail, 'funny': False}))

    def test_injury_fails_pass_but_gore_is_refused(self):
        ouch = {'seen': 'A boy on a skateboard slams into a rail and falls hard.', 'footage': 'real', 'funny': True}
        self.assertIsNone(a.real_footage(ouch))
        self.assertEqual(a.clip_kind(ouch['seen']), 'kid')
        self.assertIn('graphic', a.real_footage({**ouch, 'graphic': True}))
        self.assertIn('blood', a.real_footage({**ouch, 'seen': ouch['seen'] + ' There is blood on his knee.'}))

    def test_rankings_parts_and_compilations_are_allowed_like_the_owners_references(self):
        cfg = a.settings({})
        for title in ['Breaking things fails compilation', 'Ranking The Funniest Animal Moments',
                      'Crazy epic fails 😂 | EP 151', 'जानवरों के Gajab कारनाम part 12']:
            item = video('comp', 9_000_000)
            item['snippet']['title'] = title
            self.assertEqual([c['id'] for c in a.rank([item], set(), 'OWN', cfg)], ['comp'], title)
        item['snippet']['title'] = 'Roblox funny moments'
        self.assertEqual(a.rank([item], set(), 'OWN', cfg), [])
        self.assertTrue(any('injury' in q for q in cfg['fail_queries']))
        self.assertTrue(any('break' in q for q in cfg['fail_queries']))
        self.assertFalse(any('calming' in q or 'sleeping' in q for q in cfg['queries']))

    def test_kid_and_fail_titles_get_their_own_style(self):
        self.assertIn('failing at things', a.title_style(kind='fail'))
        self.assertIn('funny and dumb kids', a.title_style(kind='kid'))
        self.assertIn('NEVER the species', a.title_style())


class Offline(unittest.TestCase):
    def run_cycle(self, animal, discover=None, download=None):
        import tempfile
        from unittest.mock import patch
        import scheduled_clips
        tmp = tempfile.mkdtemp()
        state = {'uploads': [], 'animal': animal}
        found = [{'id': 'abc', 'channel': 'Cats', 'channel_id': 'UC1', 'url': 'https://youtu.be/abc', 'views': 900_000,
                  'long': False}]
        with patch.object(scheduled_clips, 'WORK', Path(tmp)), patch.object(scheduled_clips, 'progress', lambda *a: None), \
                patch.object(scheduled_clips, 'read', lambda *a: {}), patch.object(a, 'WORK', Path(tmp)), \
                patch.object(youtube_rules, 'spacing_wait', lambda *a: None), \
                patch.object(youtube_rules, 'streamer_problem', lambda *a: None), \
                patch.object(a, 'recent_channels', lambda *a: set()), \
                patch.object(a, 'footage_library', lambda st: None), \
                patch.object(a, 'discover', discover or (lambda *_a, **_k: ('funny cats', found))), \
                patch.object(a, 'download', download or (lambda *_a: None)):
            return a.cycle(state, {'scan_minutes': 240}, yt=object()), state

    def test_dns_errors_are_offline_and_clip_problems_are_not(self):
        import socket
        self.assertTrue(a.offline(RuntimeError("HTTPSConnectionPool(host='www.googleapis.com', port=443): Max retries "
                                               "exceeded (Caused by NameResolutionError(\"Failed to resolve\"))")))
        self.assertTrue(a.offline(socket.gaierror(11001, 'getaddrinfo failed')))
        self.assertTrue(a.offline(RuntimeError('ERROR: Unable to download webpage: <urlopen error [Errno 11001] getaddrinfo failed>')))
        self.assertFalse(a.offline(RuntimeError('same footage as xyz, which Shotsnip already used')))
        self.assertFalse(a.offline(RuntimeError('HTTP Error 429: Too Many Requests')))

    def test_a_search_with_no_internet_is_tried_again_in_minutes_not_hours(self):
        import socket, time
        def no_dns(*_a, **_k):
            raise socket.gaierror(11001, 'getaddrinfo failed')
        result, state = self.run_cycle({'used': [], 'hashes': [], 'cycles': 7}, discover=no_dns)
        self.assertEqual(result['status'], 'offline')
        self.assertEqual(state['animal']['cycles'], 7)  # the same search runs again
        self.assertIn('offline_since', state['animal'])
        later = {**state['animal'], 'last_cycle_at': time.time() - 6 * 60}
        result, state = self.run_cycle(later)  # back online 6 minutes later: the cycle runs instead of waiting 4 h
        self.assertNotEqual(result['status'], 'cycle_not_due')
        self.assertNotIn('offline_since', state['animal'])

    def test_a_download_cut_off_by_the_internet_keeps_the_short(self):
        def cut(*_a):
            raise RuntimeError('ERROR: Unable to download webpage: <urlopen error [Errno 11001] getaddrinfo failed>')
        result, state = self.run_cycle({'used': [], 'hashes': [], 'cycles': 2}, download=cut)
        self.assertEqual(result['status'], 'offline')
        self.assertNotIn('abc', state['animal']['used'])


class AskOwner(unittest.TestCase):
    cfg = a.settings({})

    def setUp(self):
        import tempfile
        from unittest.mock import patch
        self.tmp = Path(tempfile.mkdtemp())
        self.patches = [patch.object(a, 'PICKS', self.tmp / 'picks')]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in self.patches:
            p.stop()

    def option(self, n):
        clip = self.tmp / f'short{n}.mp4'
        clip.write_bytes(b'x')
        return {'file': str(clip), 'sha256': 'h', 'title': f'Clip {n}', 'preview': str(clip), 'seen': 'a dog',
                'source': {'views': 900_000, 'funny_score': 5, 'laughs': {'comments': 20, 'laughing': 2, 'share': 0.1}}}

    def test_only_near_misses_are_shown_to_the_owner(self):
        self.assertTrue(a.maybe_funny({'funny_score': 5}, None, self.cfg))
        self.assertTrue(a.maybe_funny({'funny_score': None}, {'comments': 20, 'laughing': 2, 'share': 0.1}, self.cfg))
        self.assertFalse(a.maybe_funny({'funny_score': 1}, {'comments': 20, 'laughing': 9, 'share': 0.45}, self.cfg))
        self.assertFalse(a.maybe_funny({'funny_score': 6}, {'comments': 30, 'laughing': 0, 'share': 0.0}, self.cfg))
        self.assertFalse(a.maybe_funny({'funny_score': None}, None, self.cfg))

    def test_each_preview_carries_its_own_number(self):
        from unittest.mock import patch
        drawn = []
        with patch.object(a, 'numbered_preview', lambda clip, n, folder: drawn.append(n) or Path(f'pick{n}.mp4')):
            sent = {}
            a.ask_owner([self.option(1), self.option(2), self.option(3)], 'q', self.cfg,
                        send=lambda videos, text, offers: sent.update(videos=videos) or 'sent')
        self.assertEqual(drawn, [1, 2, 3])
        self.assertEqual([str(v[0]) for v in sent['videos']], ['pick1.mp4', 'pick2.mp4', 'pick3.mp4'])
        self.assertIn('{number}', a.NUMBER_ASS)

    def test_the_owner_gets_every_option_and_post_buttons(self):
        sent = {}

        def send(videos, text, offers):
            sent.update(videos=videos, text=text, offers=offers)
            return 'sent'
        pick = a.ask_owner([self.option(1), self.option(2)], 'funny cats', self.cfg, send=send)
        self.assertEqual(pick['count'], 2)
        self.assertEqual(len(sent['videos']), 2)
        self.assertEqual(sent['videos'][0][1], '<b>1</b> · Clip 1\n😂 2/20 laughing · funny 5/10 · 900K views')
        self.assertEqual([o[1]['choice'] for o in sent['offers']], ['1', '2', 'skip'])
        self.assertEqual([o[2] for o in sent['offers']], ['✅ 1', '✅ 2', '⏭ Skip'])
        self.assertIn('No answer in 30 min: I post the funniest', sent['text'])
        self.assertEqual([a._views(v) for v in (812_000, 1_530_000, 2_000_000, 950)], ['812K', '1.5M', '2M', '950'])
        self.assertTrue((self.tmp / 'picks' / f"{pick['id']}.json").is_file())
        # Telegram down: nobody was asked, so nothing is left waiting
        self.assertIsNone(a.ask_owner([self.option(3)], 'q', self.cfg, send=lambda *x: 'failed: Timeout'))
        self.assertEqual(len(list((self.tmp / 'picks').glob('*.json'))), 1)

    def test_the_chosen_clip_becomes_the_next_post_and_nothing_posts_without_a_choice(self):
        import json, time
        from unittest.mock import patch
        import scheduled_clips
        pick = a.ask_owner([self.option(1), self.option(2)], 'q', self.cfg, send=lambda *x: 'sent')
        state = {'uploads': [], 'animal': {'pick': pick}}
        with patch.object(scheduled_clips, 'WORK', self.tmp), patch.object(scheduled_clips, 'progress', lambda *x: None):
            self.assertEqual(a.settle_pick(state, state['animal'], self.cfg), 'waiting')
            self.assertNotIn('ready', state['animal'])
            (self.tmp / 'picks' / f"{pick['id']}.choice.json").write_text(json.dumps({'choice': '2'}))
            self.assertEqual(a.settle_pick(state, state['animal'], self.cfg), 'chosen')
            self.assertEqual(state['animal']['ready']['title'], 'Clip 2')
            self.assertNotIn('pick', state['animal'])
            self.assertEqual(list((self.tmp / 'picks').glob('*')), [])
            # skipped: dropped, never posted
            pick = a.ask_owner([self.option(3), self.option(4)], 'q', self.cfg, send=lambda *x: 'sent')
            state = {'uploads': [], 'animal': {'pick': pick}}
            (self.tmp / 'picks' / f"{pick['id']}.choice.json").write_text(json.dumps({'choice': 'skip'}))
            self.assertEqual(a.settle_pick(state, state['animal'], self.cfg), 'skip')
            self.assertNotIn('ready', state['animal'])
            self.assertNotIn('pick', state['animal'])

    def test_no_answer_in_half_an_hour_posts_the_funniest_one(self):
        import time
        from unittest.mock import patch
        import scheduled_clips
        weak, best, viral = self.option(1), self.option(2), self.option(3)
        best['source'] = {**best['source'], 'funny_score': 6}
        viral['source'] = {**viral['source'], 'views': 9_000_000}  # more views, but less funny
        self.assertIs(a.best_option([weak, best, viral]), best)
        self.assertIs(a.best_option([weak, viral]), viral)  # same score and laughs: views decide
        told = []
        pick = a.ask_owner([weak, best, viral], 'q', self.cfg, send=lambda *x: 'sent')
        state = {'uploads': [], 'animal': {'pick': pick}}
        with patch.object(scheduled_clips, 'WORK', self.tmp), patch.object(scheduled_clips, 'progress', lambda *x: None), \
                patch.object(a, 'tell_owner', lambda cfg, text: told.append(text)):
            pick['asked_at'] = time.time() - 29 * 60
            self.assertEqual(a.settle_pick(state, state['animal'], self.cfg), 'waiting')
            pick['asked_at'] = time.time() - 31 * 60
            self.assertEqual(a.settle_pick(state, state['animal'], self.cfg), 'auto')
        self.assertEqual(state['animal']['ready']['title'], 'Clip 2')
        self.assertIn('went with 2', told[0])
        self.assertEqual(self.cfg['pick_wait_minutes'], 30)