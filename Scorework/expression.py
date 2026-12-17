"""Performance-supported timing and ornamental notation for piano.

All positions are in quarter notes. The detection MIDI is read only.
"""
from collections import defaultdict, Counter
from statistics import median
import xml.etree.ElementTree as ET
import numpy as np


def correct_boundary(score, data):
    """Repair a misplaced attack and surplus pulse at a repeated phrase boundary."""
    from refine import attacks
    rows = score.notes
    sec = np.asarray(data['ref_onset'])
    groups = attacks(rows)
    times = [float(median(sec[ix])) for _, ix in groups]
    shapes = [tuple(sorted(rows[ix, 0])) for _, ix in groups]
    pairs = defaultdict(list)
    for k in range(len(groups)-1):
        a,b = groups[k][0],groups[k+1][0]
        if b-a == 1 and times[k+1]>times[k]:
            pairs[shapes[k],shapes[k+1]].append(times[k+1]-times[k])
    edits = []
    for j in range(1,len(groups)-2):
        t,ix=groups[j]
        u,stray=groups[j+1]
        v,next_ix=groups[j+2]
        if (len(ix)<2 or len(stray)!=1 or len(next_ix)<2 or v-t!=2
                or not 0 < v-u <= .25
                or abs(times[j+1]-times[j])>.055 or rows[stray[0],0] in shapes[j]):
            continue
        bar = int(np.searchsorted(score.bar_starts,t,side='right')-1)
        if bar<0 or bar+1>=len(score.bar_starts) or score.bar_starts[bar+1]!=v:
            continue
        if score.bar_lengths[bar] <= 1 or max(rows[ix+stray,2])>1:
            continue
        shape=tuple(sorted(rows[ix+stray,0]))
        support=pairs.get((shape,shapes[j+2]),[])
        local=[]
        for k in range(max(j-10,0),min(j+12,len(groups)-1)):
            dt=groups[k+1][0]-groups[k][0]
            if j<=k<=j+1 or dt<.25:
                continue
            rate=(times[k+1]-times[k])/dt
            if .12<rate<1.6:
                local.append(rate)
        span=times[j+2]-times[j]
        if (not support or len(local)<4 or not .72<span/median(local)<1.32
                or not any(.75<span/rate<1.3 for rate in support)):
            continue
        edits.append((bar,stray[0],t,v,dict(seconds=round(times[j+2],3), at=v,
                      change=-1, pitch=int(rows[stray[0],0]), agreeing_repeats=len(support))))
    for bar,i,t,v,_ in reversed(edits):
        rows[i,1]=t
        rows[rows[:,1]>=v,1]-=1
        score.bar_starts[bar+1:]-=1
        score.bar_lengths[bar]-=1
    return [record for *_,record in edits]


def remove(note,*tags):
    for child in list(note):
        if child.tag in tags:
            note.remove(child)


def grace(note,kind='16th'):
    remove(note,'chord','duration','dot','beam','stem')
    note.insert(0,ET.Element('grace',slash='yes'))
    note.find('type').text=kind


def beam(note,number,edge):
    entry=ET.Element('beam',number=str(number))
    entry.text=edge
    marks=note.find('notations')
    if marks is None:
        note.append(entry)
    else:
        note.insert(list(note).index(marks),entry)


def plain(events, owner):
    return (len({owner[n] for _,_,n in events})==1
            and len({n.findtext('voice') for _,_,n in events})==1
            and all(n.find('tie') is None and n.find('type') is not None
                    and n.find('time-modification') is None and all(mark.tag=='arpeggiate' for mark in n.findall('notations/*'))
                    for _,_,n in events))


def melody(by,owner,report):
    """Separate an upper appoggiatura from its resolution, preserving meter."""
    patterns=defaultdict(list)
    for t in sorted(by):
        if t%1:
            continue
        line=[by.get(t+k/4,[]) for k in range(4)]
        if not all(len(g)==1 and g[0][1]==.25 for g in line):
            continue
        notes=[g[0] for g in line]
        if not plain(notes,owner):
            continue
        a,b,c,d=[p for p,_,_ in notes]
        if not (1<=a-b<=2 and 1<=b-c<=2):
            continue
        # An upper neighbour resolving onto a recently sounded note, or
        # a turn that circles the principal via its lower leading tone.
        turn = b==d and b-c==1
        descent = (1<=c-d<=2 and not by.get(t-.25)
                   and b in [p for p,_,_ in by.get(t-.5,[])])
        if turn or descent:
            patterns[a-b,b-c,c-d].append((t,notes))
    count=0
    for motif in patterns.values():
        if len(motif)<2:
            continue
        for t,notes in motif:
            first,main,third,last=[n for _,_,n in notes]
            if first.findtext('beam')!='begin' or last.findtext('beam')!='end':
                continue
            grace(first)
            main.find('duration').text=str(2*int(main.findtext('duration')))
            main.find('type').text='eighth'
            remove(main,'beam')
            beam(main,1,'begin')
            for n,edge in ((third,'begin'),(last,'end')):
                remove(n,'beam')
                beam(n,1,'end' if n is last else 'continue')
                beam(n,2,edge)
            count+=1
    report['appoggiaturas']=count


def bass_runs(by,owner,report):
    """Find rising rolled triads leading to repeated upper-octave pulses."""
    candidates=[]
    for t in sorted(by):
        if t%1:
            continue
        first=by[t]
        if first[0][1] not in (.25,.5):
            continue
        second=by.get(t+.25,[]) if first[0][1]==.25 else []
        if first[0][1]==.25 and (not second or second[0][1]!=.25):
            continue
        events=first+second
        answer=by.get(t+.5,[])
        if not plain(events,owner):
            continue
        top=min(e[0] for e in events)+12
        if not (len(answer)==1 and answer[0][0]==top):
            if not (len(events)>=3 and events[-1][0]==top and
                    any(n.find('.//arpeggiate') is not None for _,_,n in events)):
                continue
            answer=[None]
        if len(events)<2 or top>65 or top-min(p for p,_,_ in events)!=12:
            continue
        steps=[p-top+12 for p,_,_ in events]
        if (steps!=sorted(set(steps)) or any(x not in (0,3,4,6,7,12) for x in steps)
                or len(set(steps)&{3,4})>1 or len(set(steps)&{6,7})>1):
            continue
        if len(events)<3 and 12 in steps:
            continue
        candidates.append((t,events,answer[0],steps))
    # Require a family of rolls, including at least one clearly spread attack.
    if len(candidates)<3 or not any(ev[0][1]==.25 or 12 in steps for _,ev,_,steps in candidates):
        return
    rolls=0
    ornaments=0
    for t,events,answer,steps in candidates:
        nearby=[q for q,_,_,_ in candidates if abs(q-t)<=8]
        if len(nearby)<2:
            continue
        # If the upper octave was delayed to the next pulse, treat it
        # as the arrival of the roll and preserve the gap as a rest.
        delayed=steps[-1]!=12
        if delayed:
            if answer is None or owner[events[0][2]] is not owner[answer[2]] or not plain(events+[answer],owner):
                continue
            if len(steps)<2 or not any(x in (3,4) for x in steps):
                continue
        lead=events[0][2]
        primary=answer[2] if delayed else events[-1][2]
        lower=events if delayed else events[:-1]
        beams=[b.text for b in lead.findall('beam') if b.get('number')=='1']
        units=sum(int(n.findtext('duration')) for _,_,n in events if n.find('chord') is None)
        if delayed and int(primary.findtext('duration'))!=units:
            continue
        for _,_,n in events:
            remove(n,'notations')
        for j,(_,_,n) in enumerate(lower):
            grace(n,'32nd')
            if len(lower)>1:
                for k in (1,2,3):
                    beam(n,k,'begin' if j==0 else 'end' if j==len(lower)-1 else 'continue')
        remove(primary,'chord','beam')
        primary.find('type').text='eighth'
        primary.find('duration').text=str(units)
        if delayed:
            m=owner[primary]
            rest=ET.Element('note')
            ET.SubElement(rest,'rest')
            ET.SubElement(rest,'duration').text=str(units)
            ET.SubElement(rest,'voice').text=primary.findtext('voice')
            ET.SubElement(rest,'type').text='eighth'
            ET.SubElement(rest,'staff').text=primary.findtext('staff')
            m.insert(list(m).index(primary)+1,rest)
        elif beams:
            beam(primary,1,beams[0])
        rolls+=1
        ornaments+=len(lower)
    report.update(bass_rolls=rolls,bass_graces=ornaments)


def apply_figures(root,events,short,report,performance,trill_map):
    by=[defaultdict(list),defaultdict(list)]
    owner={n:m for m in root.findall('./part/measure') for n in m.findall('note')}
    for t,p,h,d,item,lead in events:
        by[h][t].append((p,d,item))
    if performance is None:
        return
    notes,data=performance
    timing=Timing(notes,data,events)
    report['fast_staccatos']=fast_release(by[0],timing,short)
    if report['fast_staccatos']:
        # A clipped phrase ending following a run is poor evidence of a
        # detached quarter. Filter isolated long marks in fast passages.
        for t,p,h,d,n,lead in events:
            if d>=1 and (t,p) in short and any(
                any(l<=.5 for _,l,_ in staff.get(t-f,[]))
                for staff in by for f in (.25,.5,.75)
            ):
                short.discard((t,p))
    report['trills']=trills(by[0],owner,trill_map)
    report['chord_graces']=upper_neighbours(by[0],owner)
    melody(by[0],owner,report)
    bass_runs(by[1],owner,report)


class Timing:
    """Map engraved events to performed keys across local re-barring."""
    def __init__(self,notes,data,events):
        self.keys=defaultdict(list)
        self.on=np.asarray(data['ref_onset'])
        self.off=np.asarray(data['ref_offset'])
        for i,(p,t,d,h) in enumerate(notes):
            self.keys[round(t,6),int(p)].append(i)
        votes=defaultdict(Counter)
        for t,p,h,d,n,lead in events:
            for delta in (0,-1,1,-2,2):
                if (round(t+delta,6),p) in self.keys:
                    votes[int(t)][delta]+=1
        self.delta={}
        for beat in votes:
            local=Counter(votes[beat])
            for k in range(beat-1,beat+2):
                local.update(votes.get(k,{}))
            if local:
                self.delta[beat]=local.most_common(1)[0][0]

    def key(self,t,p):
        ids=self.keys.get((round(t+self.delta.get(int(t),0),6),int(p)),[])
        return ids[0] if ids else None


def fast_release(by,timing,short):
    """Use repeated short releases relative to a subdivision, not a full beat."""
    candidates=defaultdict(list)
    for t in sorted(by):
        if t%1:
            continue
        motif=[by.get(t+i/4,[]) for i in range(4)]
        if not all(len(g)==1 and g[0][1]==.25 for g in motif):
            continue
        pitches=[g[0][0] for g in motif]
        ids=[timing.key(t+i/4,p) for i,p in enumerate(pitches)]
        if None in ids:
            continue
        intervals=np.diff(timing.on[ids])
        unit=median(intervals)
        if unit<=0 or min(intervals)<.65*unit or max(intervals)>1.45*unit:
            continue
        gates=(timing.off[ids]-timing.on[ids])/unit
        candidates[tuple(np.diff(pitches))].append((t,pitches,gates))
    count=0
    for motif in candidates.values():
        # Require a repeated gesture, a released ending, and supporting
        # contrast with the beginning. Avoid tagging an isolated fast run.
        times={t for t,_,_ in motif}
        paired=[row for row in motif if row[0]-1 in times or row[0]+1 in times]
        if len(paired)<2:
            continue
        typical=np.median([g for _,_,g in paired],axis=0)
        if not (typical[3]<.70 and typical[2]<.85 and
                np.mean(typical[:2])>np.mean(typical[2:])+.12):
            continue
        for t,p,gate in paired:
            if max(gate[2:])<1.05 and min(gate[2:])<.76:
                for i in (2,3):
                    short.add((t+i/4,p[i]))
                    count+=1
    return count


def upper_neighbours(by,owner):
    """Resolve a repeated upper dissonance onto a complete major/minor triad."""
    groups=defaultdict(list)
    for t,chord in sorted(by.items()):
        if len(chord)!=4 or not plain(chord,owner) or not all(d==.5 for _,d,_ in chord):
            continue
        pitches=tuple(p for p,_,_ in chord)
        a,b,c,d=pitches
        if (b-a,c-b) in ((3,4),(4,3)) and d-c in (1,2):
            groups[pitches].append((t,chord))
    count=0
    for series in groups.values():
        ts={t for t,_ in series}
        for t,chord in series:
            if sum(t+k/2 in ts for k in (-2,-1,1,2))<2:
                continue
            top=chord[-1][2]
            first=chord[0][2]
            m=owner[first]
            if top.find('chord') is None or top.find('notations') is not None:
                continue
            m.remove(top)
            grace(top)
            m.insert(list(m).index(first),top)
            count+=1
    return count


def trills(by,owner,trill_map):
    """Fold a rapid alternating neighbour figure with a two-note turn."""
    count=0
    beats=defaultdict(list)
    for u in sorted(by):
        beats[int(u)].extend(by[u])
    for t,seq in beats.items():
        if t not in by:
            continue
        if not 6<=len(seq)<=10:
            continue
        p=[v[0] for v in seq]
        notes=[v[2] for v in seq]
        if (p[0]!=p[-1] or not 1<=p[1]-p[0]<=2 or not 1<=p[0]-p[-2]<=2
                or set(p[:-2])!={p[0],p[1]} or p[:-2].count(p[1])<2
                or any(n.find('tie') is not None or n.find('chord') is not None for n in notes)
                or len({n.findtext('voice') for n in notes})!=1
                or len({owner[n] for n in notes})!=1):
            continue
        m=owner[notes[0]]
        start=list(m).index(notes[0])
        if list(m)[start:start+len(seq)]!=notes or abs(sum(x[1] for x in seq)-1)>.0001:
            continue
        total=sum(int(n.findtext('duration')) for n in notes)
        if total%8 or any(mark.tag!='tuplet' for n in notes for mark in n.findall('notations/*')):
            continue
        trill_map[t]=p[:-2]
        for n in notes[1:-2]:
            m.remove(n)
        for n in (notes[0],notes[-2],notes[-1]):
            remove(n,'beam','time-modification','notations','dot','stem')
        lead=notes[0]
        lead.find('duration').text=str(total*3//4)
        lead.find('type').text='eighth'
        lead.insert(list(lead).index(lead.find('type'))+1,ET.Element('dot'))
        ornaments=ET.SubElement(ET.SubElement(lead,'notations'),'ornaments')
        ET.SubElement(ornaments,'trill-mark')
        for n,edge in zip(notes[-2:],('begin','end')):
            n.find('duration').text=str(total//8)
            n.find('type').text='32nd'
            for level in (1,2,3):
                beam(n,level,edge)
        count+=1
    return count


def grace_clusters(root):
    """Attach grace pitches to the next attack in the same staff and voice."""
    result={}
    pending=defaultdict(list)
    for n in root.findall('./part/measure/note'):
        key=(n.findtext('staff','1'),n.findtext('voice','1'))
        p=n.find('pitch')
        if p is None:
            pending.pop(key,None)
        elif n.find('grace') is not None:
            pitch=(12*(int(p.findtext('octave'))+1)+int(p.findtext('alter',0))
                   +'C D EF G A B'.index(p.findtext('step')))
            pending[key].append(pitch)
        elif key in pending and n.find('chord') is None:
            result[n]=pending.pop(key)
    return result
