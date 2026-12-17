"""Conservative timing and articulation pass for simple-meter piano scores.
All edits are on a fresh copy of the prediction. Never modify the detections.
"""
from collections import Counter, defaultdict
from statistics import median
import xml.etree.ElementTree as ET
import numpy as np


def attacks(notes):
    by = defaultdict(list)
    for i, (_, t, d, _) in enumerate(notes):
        if d > 0:
            by[float(t)].append(i)
    return sorted(by.items())


def realign(notes, seconds):
    # Rejoin isolated events that jumped outside the surrounding performance
    # AND coincide with a different attack in both neighbouring directions.
    groups = attacks(notes)
    times = [median(seconds[ix]) for _, ix in groups]
    order = np.argsort(times)
    sorted_times = np.array(times)[order]
    moved = 0
    for j in range(1, len(groups)-1):
        t, ix = groups[j]
        if len(ix) != 1 or times[j-1] <= times[j] <= times[j+1]:
            continue
        if min(abs(times[j]-times[k]) for k in (j-1,j+1)) < .25:
            continue
        for k in order[np.searchsorted(sorted_times, times[j]-.024):np.searchsorted(sorted_times,times[j]+.024)]:
            if k == j or k == 0 or k == len(groups)-1:
                continue
            u, other = groups[k]
            if (abs(t-u) >= 1 and times[k-1] < times[k] < times[k+1]
                    and notes[ix[0],0] not in notes[other,0]):
                notes[ix,1] = u
                moved += 1
                break
    return moved


def pulse(groups, seconds):
    starts = np.array([median(seconds[ix]) for _, ix in groups])
    steps = np.diff([t for t, _ in groups])
    rates = np.diff(starts)/steps
    beats = []
    for j in range(len(groups)):
        window = rates[max(0,j-5):j].tolist()+rates[j+1:j+6].tolist()
        usable = [v for v in window if .12 <= v <= 2]
        beats.append(median(usable) if len(usable)>=3 else 0)
    return starts, steps, beats


def repair_gaps(notes, seconds):
    groups = attacks(notes)
    starts, steps, beats = pulse(groups, seconds)
    # Require the same four successive pitch sets, plus a supermajority
    # across occurrences and independent evidence from local tempo.
    patterns = defaultdict(list)
    chords = [tuple(sorted(notes[ix,0])) for _, ix in groups]
    for j in range(1,len(groups)-2):
        patterns[tuple(chords[j-1:j+3])].append(j)
    edits = []
    for pattern, indices in patterns.items():
        if len(indices)<3 or len(set(pattern))<3:
            continue
        target, votes = Counter(steps[j] for j in indices).most_common(1)[0]
        if votes*3 < 2*len(indices) or target not in (1,2,3):
            continue
        supporters = [j for j in indices if steps[j]==target and beats[j] and
                      abs((starts[j+1]-starts[j])/beats[j]-target)<.32]
        if len(supporters)<2:
            continue
        for j in indices:
            if not beats[j] or abs(target-steps[j]) != 1:
                continue
            observed = (starts[j+1]-starts[j])/beats[j]
            if abs(observed-target) <= .24:
                edits.append(dict(at=groups[j+1][0], seconds=round(float(starts[j+1]),3),
                                  change=float(target-steps[j]), agreeing_repeats=len(supporters)))
    # Apply in reverse order so positions refer to the unedited grid.
    for edit in sorted(edits,key=lambda e:e['at'],reverse=True):
        notes[notes[:,1]>=edit['at'],1] += edit['change']
    return edits


def split_attacks(notes,seconds):
    groups = attacks(notes)
    starts, steps, beats = pulse(groups, seconds)
    moved = 0
    for j,(t, ix) in enumerate(groups):
        if not j or steps[j-1]!=1 or len(ix)<3 or not beats[j]:
            continue
        # A distinct attack halfway between beats, separated in both hands.
        span = starts[j]-starts[j-1]
        if not .8*beats[j] < span < 1.2*beats[j]:
            continue
        earlier = [i for i in ix if .38 < (starts[j]-seconds[i])/span < .62]
        if (len(set(notes[earlier,3]))==2 and len(earlier)*2<len(ix)
                and all(abs(seconds[i]-starts[j]) < .12*span for i in ix if i not in earlier)):
            # Free the moving voice. Preserve any independent held bass.
            for i in earlier:
                prior=[k for k in groups[j-1][1] if notes[k,3]==notes[i,3]]
                if prior:
                    moving=min(prior,key=lambda k:abs(notes[k,0]-notes[i,0]))
                    if abs(notes[moving,0]-notes[i,0])<=5:
                        notes[moving,2]=.5
            notes[earlier,1] -= .5
            notes[earlier,2] = .5
            moved += len(earlier)
    return moved


def recurring_hands(notes,groups):
    # When a repeated passage suddenly loses a hand, prefer a known
    # playable two-hand split from a matching neighbouring sequence.
    windows=defaultdict(list)
    for i in range(len(groups)-2):
        chunk=groups[i:i+3]
        key=tuple((t-chunk[0][0],tuple(sorted(notes[ix,0]))) for t,ix in chunk)
        if len(set(c for _,c in key))>=2:
            windows[key].append(i)
    moved=0
    for indices in windows.values():
        if len(indices)<2:
            continue
        for offset in range(3):
            sets=[sorted(groups[i+offset][1],key=lambda k:notes[k,0]) for i in indices]
            splits={tuple(notes[ix,3]) for ix in sets if len(set(notes[ix,3]))==2}
            if len(splits)!=1:
                continue
            split=next(iter(splits))
            for ix in sets:
                if len(set(notes[ix,3]))==1 and np.ptp(notes[ix,0])>=8:
                    moved+=int(np.sum(notes[ix,3]!=split))
                    notes[ix,3]=split
    return moved


def syncopation(notes,groups,pickup,short,held,beats,split):
    # In a run of syncopated triple-meter figures, distinguish the sustained
    # upper voice from the accompanying chords and leave beat two free below.
    by={t:ix for t,ix in groups}
    figures={}
    for j,(t,ix) in enumerate(groups[:-3]):
        if (t+1-pickup)%3 or [u-t for u,_ in groups[j+1:j+4]] != [1,2,3]:
            continue
        upper=sorted([i for i in ix if notes[i,3]==0],key=lambda i:notes[i,0])
        bass=[i for i in ix if notes[i,3]==1]
        answer=by[t+2]
        if (len(upper)!=2 or not bass or len(answer)!=1 or notes[answer[0],3]!=0
                or 1 not in notes[by[t+1],3] or 1 not in notes[by[t+3],3]
                or min(notes[by[t+1],2])<1 or max(notes[by[t+1],2])>3
                or not beats[j] or not (max(notes[ix,2])==2 or held[upper[-1]]>1.5*beats[j])
                or abs(notes[upper[-1],0]-notes[answer[0],0])>5):
            continue
        figures[t]=(upper,bass)
    used=0
    for t,(upper,bass) in figures.items():
        if not (t-3 in figures or t+3 in figures):
            continue
        used+=1
        split.append(t)
        notes[upper[-1],2]=2
        notes[upper[0],2]=1
        notes[by[t+1],2]=1
        # Let the pickup end its preceding legato phrase unless it
        # continues detached accompaniment from the preceding bar.
        detached_entry = t-3 in figures or any(
            (t-2, int(notes[i,0])) in short for i in by.get(t-2, []) if notes[i,3]==1
        )
        for u in ((t,t+1) if detached_entry else (t+1,)):
            short.update((u,int(notes[i,0])) for i in by[u] if notes[i,3]==1)
    return used


def refine(notes, data, rebar, meter, pickup, bass=True):
    seconds = np.asarray(data['ref_onset'],dtype=float)
    held = np.asarray(data['ref_offset'])-seconds
    report = dict(rejoined=realign(notes,seconds), split=split_attacks(notes,seconds))
    report['beat_changes'] = repair_gaps(notes,seconds) if rebar else []
    groups = attacks(notes)
    starts, steps, beats = pulse(groups,seconds)
    report['staff_moves']=recurring_hands(notes,groups)
    from phrasing import balance_hands, sustain_bass, close_phrases, detached
    report['staff_moves'] += balance_hands(notes, groups)
    bar = int(meter.split('/')[0])
    if bass:
        report['bass'] = sustain_bass(notes, groups, held, beats, bar, pickup)
    short = set()
    changed = 0
    for hand in (0,1):
        following = None
        for j in reversed(range(len(groups))):
            t,ix = groups[j]
            chord = [i for i in ix if notes[i,3]==hand]
            if not chord:
                continue
            if following is not None and beats[j]:
                gap = groups[following][0]-t
                length = median(held[chord])/beats[j]
                release = median(held[chord]) / max(.01,starts[following]-starts[j])
                if gap>=1 and length<.64 and release<.62 and min(notes[chord,2])>=1:
                    for i in chord:
                        short.add((t,int(notes[i,0])))
                        if notes[i,2] == 2 and gap>=2 and held[i]<beats[j]:
                            notes[i,2]=1
                            changed+=1
            following = j
    short = detached(notes, groups, short, held, beats, np.asarray(data.get('ref_vel', np.full(len(notes), 64))))
    if rebar:
        changed += close_phrases(notes, groups, held, beats, bar, pickup)
    if rebar and meter=='3/4':
        report['split_melody'] = []
        report['syncopated_figures']=syncopation(notes,groups,pickup,short,held,beats,report['split_melody'])
    report['shortened_notes']=changed
    # Suggest a slur only when a compact group has actual key overlap
    # (or close release) between attacks and a clear separation at the end.
    slurs=[]
    for hand in (0,1):
        run=[]
        for t,ix in groups:
            chord=[i for i in ix if notes[i,3]==hand]
            if not chord:
                continue
            if run:
                prev, last=run[-1]
                gap=median(seconds[chord])-median(seconds[last])
                independent = (hand==1 and any(notes[k,2] > t-prev for k in last))
                connected=(not independent and gap>0 and max(held[last])>=.92*gap and t-prev<=2 and
                           not any((prev,int(notes[k,0])) in short for k in last))
                if not connected:
                    if 3<=len(run)<=6 and run[-1][0]-run[0][0]<=6:
                        slurs.append((hand,run[0][0],run[-1][0]))
                    run=[]
            run.append((t,chord))
    return report, short, slurs


DYNAMICS={"pp":42,"p":54,"mp":64,"mf":76,"f":88,"ff":102}


def score_events(root):
    """Read absolute positions, respecting pickup, backup, voices and chords."""
    origin=0
    division=1
    for measure in root.findall('./part/measure'):
        cursor=end=0
        lead=None
        for item in measure:
            if item.tag=='attributes' and item.find('divisions') is not None:
                division=int(item.findtext('divisions'))
            if item.tag in ('backup','forward'):
                cursor+=int(item.findtext('duration'))/division*(-1 if item.tag=='backup' else 1)
            if item.tag!='note' or item.find('grace') is not None:
                continue
            dur=int(item.findtext('duration','0'))/division
            if item.find('chord') is None:
                at=origin+cursor
                cursor+=dur
                end=max(end,cursor)
                lead=item
            p=item.find('pitch')
            if p is None or lead is None:
                continue
            n=12*(int(p.findtext('octave'))+1)+int(p.findtext('alter',0))+'C D EF G A B'.index(p.findtext('step'))
            yield round(at,6),n,int(item.findtext('staff','1'))-1,dur,item,lead
        origin+=end


def notation(note):
    marks=note.find('notations')
    return marks if marks is not None else ET.SubElement(note,'notations')


def mark_score(path, opening, changes, short, slurs, performance=None, trill_map=None):
    raw=path.read_bytes()
    root=ET.fromstring(raw)
    if opening in DYNAMICS:
        first=root.find('./part/measure/direction/direction-type/dynamics')
        if first is None:
            measure=root.find('./part/measure')
            direction=ET.Element('direction',placement='below')
            first=ET.SubElement(ET.SubElement(direction,'direction-type'),'dynamics')
            ET.SubElement(direction,'staff').text='1'
            measure.insert(next((i for i,e in enumerate(measure) if e.tag=='note'),len(measure)),direction)
        first.clear()
        ET.SubElement(first,opening)
    if changes is not None:
        from expression import apply_figures
        apply_figures(root, list(score_events(root)), short, changes, performance, {} if trill_map is None else trill_map)
        anchors={}
        marked=set()
        for t,p,h,d,item,lead in score_events(root):
            if item.find('tie') is not None or lead.find('tie') is not None:
                continue
            anchors.setdefault((h,t),lead)
            if (t,p) not in short or lead in marked or d>1:
                continue
            marks=notation(lead)
            arts=marks.find('articulations')
            if arts is None:
                arts=ET.SubElement(marks,'articulations')
            if arts.find('staccato') is None:
                ET.SubElement(arts,'staccato')
                marked.add(lead)
        changes.update(staccatos=len(marked),slurs=0)
        if root.find('.//slur') is None:
            for h,a,b in slurs:
                first,last=anchors.get((h,a)),anchors.get((h,b))
                if first is None or last is None or first in marked:
                    continue
                if first.findtext('voice')!=last.findtext('voice'):
                    continue
                for note,kind in ((first,'start'),(last,'stop')):
                    ET.SubElement(notation(note),'slur',type=kind,number=str(h+1))
                changes['slurs']+=1
    path.write_bytes(raw[:raw.index(b'<score-partwise')]+ET.tostring(root, encoding='utf-8'))
    return root


def listening_notes(root, trill_map=None):
    """Play the engraved voices, merging ties and separating detached notes."""
    notes=[]
    active={}
    from expression import grace_clusters
    before=grace_clusters(root)
    offsets={}
    for t,p,h,d,item,lead in score_events(root):
        if d<=0:
            continue
        if item is lead and lead in before:
            cluster=before[lead]
            borrow=min(d*.5,.125*len(cluster),.25)
            step=borrow/len(cluster)
            for k,grace_pitch in enumerate(cluster):
                notes.append([grace_pitch,t+k*step,step,h])
            offsets[lead]=borrow
        if trill_map and t in trill_map and item.find('.//trill-mark') is not None:
            figure=trill_map[t]
            for k,trill_pitch in enumerate(figure):
                notes.append([trill_pitch,t+d*k/len(figure),d/len(figure),h])
            continue
        if item.find('tie[@type="stop"]') is not None and (h,p,t) in active:
            row=active.pop((h,p,t))
            row[2]+=d
        else:
            delay=min(offsets.get(lead,0),d*.5)
            row=[p,t+delay,d-delay,h]
            notes.append(row)
        if item.find('tie[@type="start"]') is not None:
            active[h,p,round(t+d,6)]=row
        elif lead.find('.//staccato') is not None:
            row[2]*=.48
    return np.array(notes,dtype=float)


def dynamics(midi,root):
    changes=[]
    t=0
    division=1
    for measure in root.findall('./part/measure'):
        cursor=end=0
        for item in measure:
            if item.tag=='attributes' and item.find('divisions') is not None:
                division=int(item.findtext('divisions'))
            if item.tag=='direction':
                mark=item.find('direction-type/dynamics')
                if mark is not None and len(mark) and mark[0].tag in DYNAMICS:
                    changes.append((round((t+cursor)*midi.ticks_per_beat),DYNAMICS[mark[0].tag]))
            if item.tag in ('backup','forward','note') and item.find('chord') is None:
                cursor+=int(item.findtext('duration','0'))/division*(-1 if item.tag=='backup' else 1)
                end=max(end,cursor)
        t+=end
    changes.sort()
    for track in midi.tracks[1:]:
        tick=i=0
        velocity=64
        for event in track:
            tick+=event.time
            while i<len(changes) and changes[i][0]<=tick:
                velocity=changes[i][1]
                i+=1
            if event.type=='note_on' and event.velocity:
                event.velocity=velocity
