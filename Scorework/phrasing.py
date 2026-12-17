"""Musical context for piano refinement. All times are in quarter notes."""
from collections import defaultdict
from contextlib import contextmanager
from statistics import median

import numpy as np


def balance_hands(notes, groups):
    """Resolve conflicting splits of a recurring chord in a matching phrase.

    Prefer balanced hands on four-note chords. On three-note chords, avoid
    putting the inner line above middle C on the bass staff when a matching
    realization keeps it comfortably within reach on the treble staff.
    """
    contexts = defaultdict(list)
    for j in range(len(groups)-2):
        phrase = groups[j:j+3]
        key = tuple((t-phrase[0][0], tuple(sorted(notes[ix, 0]))) for t, ix in phrase)
        if len(set(p for _, p in key)) >= 2:
            contexts[key].append(j)
    moves = 0
    for indices in contexts.values():
        if len(indices) < 2:
            continue
        for offset in range(3):
            sets = [sorted(groups[j+offset][1], key=lambda k: notes[k, 0]) for j in indices]
            pitches = notes[sets[0], 0]
            options = {tuple(notes[ix, 3]) for ix in sets}
            if len(options) == 1:
                continue
            if len(pitches) == 4:
                split = (1, 1, 0, 0)
            elif len(pitches) == 3 and pitches[1] <= 60 and pitches[1]-pitches[0] <= 7:
                split = (1, 1, 0)
            elif len(pitches) == 3 and pitches[1] > 60 and pitches[2]-pitches[1] <= 12:
                split = (1, 0, 0)
            else:
                continue
            if split in options:
                for ix in sets:
                    moves += int(np.sum(notes[ix, 3] != split))
                    notes[ix, 3] = split
    return moves


def sustain_bass(notes, groups, held, beats, bar, origin):
    """Separate an upper pedal tone from the moving bass underneath.

    A long note has to be justified by duration, repeated voicing or both.
    Stop at a new attack of the same pitch, at a new chord or at a gap.
    """
    bass = []
    for j, (t, ix) in enumerate(groups):
        chord = sorted((i for i in ix if notes[i, 3] == 1), key=lambda i: notes[i, 0])
        if chord:
            bass.append((t, chord, beats[j]))
    changes = []
    def set_length(i, length, reason):
        if notes[i, 2] != length:
            changes.append(dict(beat=float(notes[i, 1]), pitch=int(notes[i, 0]),
                                before=float(notes[i, 2]), after=float(length), reason=reason))
            notes[i, 2] = length

    candidates = defaultdict(list)
    for j, (t, ix, pulse) in enumerate(bass[:-1]):
        if not pulse or (t-origin) % bar or max(notes[ix, 0]) >= 60:
            continue
        gap = bass[j+1][0] - t
        # All keys of a downbeat chord sound until the next bar, with no
        # intervening bass. Keep the whole bar instead of a trailing rest.
        if (gap == bar and len(ix) >= 2 and np.all(notes[ix, 2] == bar-1)
                and min(held[ix]) >= .9*bar*pulse):
            for i in ix:
                set_length(i, bar, 'held chord')
        if len(ix) != 2 or gap != bar or min(notes[ix, 2]) < bar:
            continue
        low, top = ix
        pitch = notes[top, 0]
        if pitch - notes[low, 0] > 12 or held[top] < .88*bar*pulse:
            continue
        for k in range(j+1, min(len(bass), j+4*bar+1)):
            u, other, _ = bass[k]
            if u-t > 4*bar or u-bass[k-1][0] > bar:
                break
            if pitch in notes[other, 0]:
                if (u-t > 2*bar and u-t <= 4*bar and ((u-t) % bar == 0 or len(other) == 1)
                        and (len(other) == 2 and notes[other[0], 0] == notes[low, 0]
                             or len(other) == 1)):
                    candidates[tuple(notes[ix, 0])].append((top, u-t, held[top]/pulse))
                break
            if len(other) != 1 or not 0 < pitch-notes[other[0], 0] <= 12:
                break
    for runs in candidates.values():
        for i, span, gate in runs:
            if gate >= .6*span or (len(runs) >= 2 and max(x[2] for x in runs) >= 2*bar):
                set_length(i, span, 'pedal voice to next attack')
                # A rearticulated pedal can land before a downbeat. The
                # moving voice finishes at the reattack and resumes below it.
                if span % bar:
                    end = notes[i, 1] + span
                    k = next(k for k, row in enumerate(bass) if row[0] == end)
                    if k+2 < len(bass):
                        prev, left, _ = bass[k-1]
                        _, repeat, rate = bass[k]
                        after, right, _ = bass[k+1]
                        stop = end + bar
                        if (rate and len(left) == len(repeat) == len(right) == 1
                                and notes[left[0], 0] == notes[i, 0]-12
                                and notes[right[0], 0] < notes[i, 0] and after < stop
                                and bass[k+2][0] >= stop and held[repeat[0]] > .85*bar*rate):
                            set_length(left[0], end-prev, 'lower voice release')
                            set_length(repeat[0], bar, 'pedal reattack')
                            set_length(right[0], stop-after, 'lower voice release')

    # A bass may drop an octave while the upper tone is still held.
    for j in range(len(bass)-2):
        t, ix, pulse = bass[j]
        u, lower, _ = bass[j+1]
        v, answer, _ = bass[j+2]
        if (not pulse or len(ix) != 1 or len(lower) != 1 or u-t != bar
                or not 1 <= v-u < bar or (t-origin) % bar):
            continue
        i, k = ix[0], lower[0]
        if notes[i, 0]-notes[k, 0] == 12 and notes[i, 0] in notes[answer, 0]:
            if .78*(v-t) <= held[i]/pulse and notes[i, 2] == bar:
                set_length(i, v-t, 'octave overlap')
    return changes


def close_phrases(notes, groups, held, beats, bar, origin):
    """Identify detached chords and rests that would be obscured by pedal."""
    changed = 0
    for j, (t, ix) in enumerate(groups[:-1]):
        u, following = groups[j+1]
        if not beats[j] or (t-origin) % bar:
            continue
        length = held[ix]/beats[j]
        # Both hands release well before the second beat of a two-beat space.
        if (u-t == 2 and len(set(notes[ix, 3])) == 2 and max(length) < 1
                and min(notes[ix, 2]) >= 1):
            changed += int(np.sum(notes[ix, 2] > 1))
            notes[ix, 2] = 1
        # A detached answer in the top voice leaves a rest before the next
        # downbeat. Accept a long bass release under the pedal at a cadence.
        if (bar == 3 and j+2 < len(groups) and u-t == 1 and groups[j+2][0]-t == bar
                and len(ix) >= 2 and len(following) >= 2 and len(groups[j+2][1]) >= 3
                and np.all(notes[ix, 3] == 1) and np.all(notes[following, 3] == 0)
                and np.ptp(notes[following, 0]) == 12 and max(notes[ix, 2]) <= 2
                and max(notes[following, 2]) <= 2 and beats[j+1]
                and median(held[following]) < 1.15*beats[j+1]
                and max(notes[groups[j+2][1], 0]) < min(notes[following, 0])):
            for i in ix + following:
                if notes[i, 2] == 2:
                    notes[i, 2] = 1
                    changed += 1
    # Preserve parallel motion in two upper lines when they move together
    # a beat later. Pedal resonance can make one member appear tied.
    for j, (t, ix) in enumerate(groups[:-1]):
        u, following = groups[j+1]
        if u-t != 1 or not beats[j]:
            continue
        chord = sorted((i for i in ix if not notes[i,3]), key=lambda i: notes[i,0])
        answer = sorted((i for i in following if not notes[i,3]), key=lambda i: notes[i,0])
        if len(chord) != 2 or len(answer) != 2 or max(notes[chord,2]) != 2:
            continue
        steps = notes[answer,0]-notes[chord,0]
        if np.prod(steps)<=0 or max(abs(steps))>7 or abs(steps[0]-steps[1])>1:
            continue
        if (min(notes[chord,2]) == 1 and max(abs(steps)) <= 2 and
                np.ptp(held[chord]) < .2*beats[j] or
                np.ptp(notes[chord,0]) == 12 and max(held[chord]) < 1.65*beats[j]
                and max(held[answer]) < .55*beats[j]):
            changed += int(np.sum(notes[chord,2] > 1))
            notes[chord,2] = 1
    return changed


def detached(notes, groups, short, held, beats, velocities):
    """Keep local evidence for isolated releases and reject weak fragments."""
    result = set()
    for j, (t, ix) in enumerate(groups[:-1]):
        if not beats[j]:
            continue
        following, after = groups[j+1]
        gap = following-t
        lengths = held[ix]/beats[j]
        chord_cut = max(lengths) < .57 and gap >= 1
        for h in (0, 1):
            chord = [i for i in ix if notes[i, 3] == h]
            if not chord or not any((t, int(notes[i, 0])) in short for i in chord):
                continue
            octave = len(chord) == 2 and np.ptp(notes[chord, 0]) == 12
            # A single-line pickup to a sustained chord is often played
            # quickly even when it begins a connected phrase.
            if gap == 1 and min(notes[after, 2]) >= 2 and not octave:
                continue
            # A quick release after a subdivided approach often ends a
            # cadence. Do not mark the resolution detached on timing alone.
            if j and t-groups[j-1][0] < 1 and gap >= 2:
                continue
            if gap < 1 or (not chord_cut and median(lengths) > .6):
                continue
            if not chord_cut and (len(chord) < 2 or max(held[chord]) > .75*beats[j]):
                continue
            if gap == 1 and len(ix) <= 2 and not octave:
                continue
            if gap == 1 and len(ix) == 2 and np.mean(velocities[ix]) < np.mean(velocities[after])-5:
                continue
            result.update((t, int(notes[i, 0])) for i in chord)
    # Reject isolated, weak releases when the same figure is repeatedly
    # connected elsewhere. Strong short attacks may vary between repeats.
    contexts = defaultdict(list)
    for j in range(1,len(groups)-1):
        t, ix = groups[j]
        context = tuple((u-t, tuple(sorted(notes[ids,0]))) for u,ids in groups[j-1:j+2])
        contexts[context].append(j)
    for indices in contexts.values():
        if len(indices)<2:
            continue
        for j in indices:
            t,ix=groups[j]
            for i in ix:
                pitch=int(notes[i,0])
                if (t,pitch) not in result or held[i]<.46*beats[j]:
                    continue
                votes = sum((groups[k][0],pitch) in result for k in indices)
                if votes*2<=len(indices):
                    result.discard((t,pitch))
    return result


def voice_groups(layer, notes, staff, changes):
    """Split only confirmed polyphonic figures into two non-overlapping lines.

    Restore the intended duration before the XML writer groups simultaneous
    pitches. Do nothing if there is another attack in the way or if a third
    voice would be required.
    """
    from fractions import Fraction
    if not staff:
        for t in changes.get('split_melody', []):
            chord = sorted((n for n in layer if n['on']==t), key=lambda n:n['pitch'])
            if len(chord)!=2 or chord[0]['dur']!=chord[1]['dur'] or chord[0]['dur']!=2:
                continue
            if any(n['on'] < t < n['on']+n['dur'] or t < n['on'] < t+2 for n in layer):
                continue
            chord[0].update(layer='A', dur=Fraction(1))
            chord[1].update(layer='B', dur=Fraction(2))
        return
    targets = {c['beat'] for c in changes.get('bass', [])}
    inner = {c['beat'] for c in changes.get('inner_voices', [])}
    targets.update(inner)
    if not targets:
        return
    # Collect connected sets of overlapping intervals. Keep original
    # assignments outside a pedal passage, and for tuplets or crossed notes.
    blocks = []
    end = -1
    for n in sorted(layer, key=lambda n:n['on']):
        i = n['i']
        if not (0 <= i < len(notes)):
            return
        d = Fraction(float(notes[i,2])).limit_denominator(48)
        if n['on'] >= end:
            blocks.append([])
        blocks[-1].append((n,d))
        end = max(end, n['on']+max(n['dur'],d))
    for block in blocks:
        if not any(n['on'] in targets for n,d in block):
            continue
        denominators = (1, 2, 4) if any(n['on'] in inner for n,d in block) else (1,)
        if any(n.get('crossed') or n.get('roll') or n['on']!=notes[n['i'],1]
               or d.denominator not in denominators or n['on'].denominator not in denominators or d <= 0
               or notes[n['i'],3]!=staff for n,d in block):
            continue
        by = defaultdict(list)
        for n,d in block:
            by[n['on'], d].append(n)
        if len(by) < 2:
            continue
        occupied = {}
        assign = []
        for (t,d), chord in sorted(by.items(), key=lambda e:(e[0][0],-e[0][1])):
            active = {v:pair for v,pair in occupied.items() if pair[0] > t}
            if len(active) >= 2:
                break
            pitches = {n['pitch'] for n in chord}
            if any(pitches.intersection(ps) for _,ps in active.values()):
                break
            voice = 'B' if 'B' not in active else 'A'
            assigned = [(n,d,voice) for n in chord]
            assign.extend(assigned)
            occupied[voice] = (t+d,pitches)
        else:
            for n,d,voice in assign:
                n.update(layer=voice, dur=d)


@contextmanager
def independent_voices(changes, notes):
    """Install a temporary voice pass in this single-job worker only."""
    if not changes or not (changes.get('bass') or changes.get('split_melody') or changes.get('inner_voices')):
        yield
        return
    from duet.readable import pipeline
    original = pipeline.assign

    def assign(rows, staff, context):
        layer = original(rows, staff, context)
        voice_groups(layer, notes, staff, changes)
        return layer

    pipeline.assign = assign
    try:
        yield
    finally:
        pipeline.assign = original
