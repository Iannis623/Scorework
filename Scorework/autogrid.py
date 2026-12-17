"""Conservative alternatives to the pulse estimated from a piano performance.

All decisions use predicted score events and the aligned performance only.
Keep the original grid unless there is consistent evidence across phrases.
"""
from collections import Counter
from statistics import median

import numpy as np

from refine import attacks, realign, repair_gaps, split_attacks


def triple_grid(notes, seconds):
    """Distinguish a pickup into short waltz bars from two compound beats."""
    trial = notes.copy()
    trial[:, 1:3] *= 2
    realign(trial, seconds)
    split_attacks(trial, seconds)
    repair_gaps(trial, seconds)
    groups = attacks(trial)
    if len(groups) < 30 or groups[0][0] != 0:
        return
    steps = np.diff([t for t, _ in groups])
    times = [median(seconds[ix]) for _, ix in groups]
    pulse = np.diff(times)/steps
    if (np.mean(np.isin(steps, [1, 2, 3])) < .90 or
            not .23 <= median(pulse) <= .63 or np.mean(steps == 2) < .15):
        return
    # Prefer downbeats with bass and sustained harmony. A short chord on
    # the preceding subdivision should repeatedly resolve onto these.
    scores = Counter()
    sustained = Counter()
    arrivals = Counter()
    for j, (t, ix) in enumerate(groups):
        if t % 1:
            continue
        phase = int(t % 3)
        if 1 not in trial[ix, 3]:
            continue
        scores[phase] += 1
        if max(trial[ix, 2]) >= 2:
            scores[phase] += 1
            sustained[phase] += 1
            if (j and steps[j-1] == 1 and len(groups[j-1][1]) >= 2
                    and min(trial[groups[j-1][1], 2]) == 1):
                arrivals[phase] += 1
    ranked = sorted(range(3), key=lambda k: scores[k], reverse=True)
    best, second = ranked[:2]
    bars = 1 + groups[-1][0] // 3
    if (not best or scores[best] < 1.42*scores[second]
            or sustained[best] < .65*bars or arrivals[best] < .25*bars
            or groups[-1][0] % 3 != best or groups[1][0] != best):
        return
    return dict(meter='3/4', scale=2, pickup=best,
                evidence='repeated short chords resolving to sustained bass downbeats',
                arrivals=arrivals[best])


def paired_figures(notes, seconds, starts):
    """Test whether pairs of equally spaced broken chords form one bar."""
    if len(starts) < 12 or starts[0] != 0 or np.any(np.diff(starts) != 4):
        return
    groups = attacks(notes)
    if len(groups) < 2:
        return
    steps = np.diff([t for t, _ in groups])
    if np.mean(steps == .5) < .9:
        return
    by = dict(groups)
    patterns = {}
    spans = []
    for j, t in enumerate(starts[:-1]):
        part = [by.get(t+k*.5, []) for k in range(8)]
        if any(len(ix) != 1 for ix in part) or not by.get(t+4):
            continue
        ids = [ix[0] for ix in part]
        pitches = notes[ids, 0]
        if (notes[ids[0], 3] != 1 or notes[ids[0], 2] < 4
                or min(pitches[1:]) <= pitches[0] or len(set(pitches)) < 4
                or sum(notes[ids, 3] == 0) < 4):
            continue
        gaps = np.diff([*seconds[ids], median(seconds[by[t+4]])])
        if min(gaps) <= 0 or max(gaps) > 2.2*median(gaps):
            continue
        patterns[j] = tuple(pitches)
        spans.append(sum(gaps))
    if len(patterns) < .75*len(starts) or not 1.2 <= median(spans) <= 3.2:
        return
    # Demand two-bar periodicity. A continuously repeated single pattern
    # or unpaired eighth-note accompaniment is deliberately ambiguous.
    matches = Counter(j % 2 for j, shape in patterns.items() if patterns.get(j+1) == shape)
    if matches[0] < .35*len(starts) or matches[0] <= 2*matches[1]:
        return
    return dict(meter='4/4', scale=.5, pickup=0, pairs=matches[0],
                evidence='paired broken chords with a sustained bass and regular subdivisions')


def automatic_grid(score, data):
    if not len(score.meters) or len(set(score.meters)) != 1 or len(score.notes) < 30:
        return
    seconds = np.asarray(data['ref_onset'])
    if score.meters[0] == '6/8':
        return triple_grid(score.notes, seconds)
    if score.meters[0] == '4/4':
        return paired_figures(score.notes, seconds, score.bar_starts)


def held_inner_voices(notes, data, bar, origin, hand_span):
    """Recover a staggered lower-staff dyad held under an even upper line."""
    seconds = np.asarray(data['ref_onset'])
    release = np.asarray(data['ref_offset'])
    groups = attacks(notes)
    index = {t:j for j,(t,_) in enumerate(groups)}
    found = []
    for j, (t, ix) in enumerate(groups[:-2]):
        if len(ix) != 1 or (t-origin) % (bar/2):
            continue
        low = ix[0]
        p, _, span, hand = notes[low]
        if hand != 1 or span not in (bar/2, bar) or t+span not in index:
            continue
        stop = index[t+span]
        u, following = groups[j+1]
        step = u-t
        if step not in (.25, .5) or stop-j < 6 or (stop-j)*step != span or len(following)!=1:
            continue
        inner = following[0]
        q, _, length, staff = notes[inner]
        if staff != 1 or not 0 < q-p <= hand_span or length != step:
            continue
        line = groups[j+2:stop]
        if any(len(ids)!=1 or at!=u+k*step for k,(at,ids) in enumerate(line,1)):
            continue
        ids = [ids[0] for _,ids in line]
        if (min(notes[ids,0]) <= q or np.any(notes[ids,2] != step)
                or np.mean(notes[ids,3] == 0) < .70):
            continue
        end = median(seconds[groups[stop][1]])
        du = end-seconds[inner]
        dl = end-seconds[low]
        if not (seconds[low] < seconds[inner] < seconds[ids[0]] < end and
                release[low]-seconds[low] >= .68*dl and release[inner]-seconds[inner] >= .60*du):
            continue
        # A few tail notes can fall onto the lower staff where both
        # fingers are occupied. Require a continuous, playable upper line.
        misplaced = [i for i in ids if notes[i,3] == 1]
        if misplaced and (misplaced != ids[-len(misplaced):] or
                          max(abs(np.diff(notes[ids,0]))) > 12):
            continue
        found.append((low,inner,misplaced,step,span))
    counts = Counter(step for _,_,_,step,_ in found)
    edits = []
    for low,inner,moved,step,span in found:
        if counts[step] < 3:
            continue
        notes[inner,2] = span-step
        notes[moved,3] = 0
        edits.append(dict(beat=float(notes[low,1]), pitch=int(notes[inner,0]),
                          before=float(step), after=float(span-step), staff_moves=len(moved)))
    return edits


def held_final_chord(notes, data, bar, origin):
    """Complete a re-scaled final bar only if the keys actually sustain."""
    groups = attacks(notes)
    if len(groups) < 5:
        return False
    t, ix = groups[-1]
    if ((t-origin) % bar or len(ix)<3 or len(set(notes[ix,3])) < 2
            or not np.all(notes[ix,2] == bar/2)):
        return False
    seconds = np.asarray(data['ref_onset'])
    held = np.asarray(data['ref_offset'])[ix]-seconds[ix]
    tail = groups[-17:]
    rates = np.diff([median(seconds[chord]) for _,chord in tail])/np.diff([u for u,_ in tail])
    if median(rates) > 0 and min(held) >= .9*bar*median(rates):
        notes[ix,2] = bar
        return True
    return False
