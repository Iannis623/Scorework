from pathlib import Path
import numpy as np
import sys
sys.path.insert(0,str(Path(__file__).parent/'app' if (Path(__file__).parent/'app').exists() else Path(__file__).parent.parent/'Scorework'))
from refine import repair_gaps,realign,split_attacks,refine
def passage(clipped,beats=2,repeats=3):
    allnotes=[];actual=[];t=0;s=0
    for repeat in range(repeats):
        for j,p in enumerate([61,59,65,66,67,72,61,62,70,62,59,63]):
            allnotes.append([p,t,1,0])
            actual.append(s)
            gap=beats if j==5 else 1
            t+=clipped if j==5 and not repeat else gap
            s+=gap*.32
    return np.array(allnotes,dtype=float),np.array(actual)
for clipped,steps,rep,n in [(1,2,3,1),(2,1,3,1),(2,2,3,0),(1,2,2,0)]:
    score,sec=passage(clipped,steps,rep)
    assert len(repair_gaps(score,sec))==n
    if n:assert np.allclose(score[:,1]*.32,sec)
score,sec=passage(1)
sec[6:]-=.32
assert not repair_gaps(score,sec)
score,sec=passage(1)
d=dict(ref_onset=sec,ref_offset=sec+.27)
assert not refine(score,d,False,'3/4',0)[0]['beat_changes']
assert score[6,1]==6
for count in (1,2,3):
    note=np.array([[61,i,1,0] for i in range(count)],dtype=float)
    x=np.arange(count)*.33
    assert not refine(note,dict(ref_onset=x,ref_offset=x+.2),True,'4/4',0)[0]['beat_changes']
print('Beat corrections, insufficient repeats, timing disagreement, auto mode and short snippets passed.')

from phrasing import sustain_bass, detached, voice_groups
from refine import attacks

def pedal_passage(pitches, hold=3.7):
    n=np.array([[p,3*j,3,1] for j,chord in enumerate(pitches) for p in chord],dtype=float)
    gate=np.full(len(n), .95)
    gate[1]=hold
    edits=sustain_bass(n, attacks(n),gate,[.33]*len(pitches),3,0)
    return n,edits

n,edits=pedal_passage([(38,45),(40,),(43,),(41,),(38,45)])
assert n[1,2]==12 and n[0,2]==3 and len(edits)==1
for shape in [[(38,45),(40,),(45,),(41,),(38,45)],
              [(38,45),(40,),(48,),(41,),(38,45)],
              [(38,45),(40,),(41,42),(41,),(38,45)]]:
    assert not pedal_passage(shape)[1]
assert not pedal_passage([(38,45),(40,),(43,),(41,),(38,45)],hold=.5)[1]
notes=np.array([[48,0,1,1],[67,0,1,0],[43,2,2,1],[64,2,2,0]],dtype=float)
hits={(0,48),(0,67)}
assert detached(notes,attacks(notes),hits,np.array([.1,.1,.6,.6]),[.33,.33],np.full(4,70))==hits
def layer(rows):
    return [dict(i=i, pitch=int(p),on=int(t),dur=1,layer='A') for i,(p,t,_,_) in enumerate(rows)]
original=layer(n)
voice_groups(original,n,1,{'bass':edits})
assert original[1]['dur']==12 and original[1]['layer']!=original[0]['layer']
crowded=np.array([[48,0,6,1],[50,0,4,1],[52,0,3,1]],dtype=float)
fallback=layer(crowded)
voice_groups(fallback,crowded,1,{'bass':[{'beat':0}]})
assert fallback==layer(crowded)
print('Sustains, repeated-note boundaries, short releases, independent voices and crowded chord fallback passed.')

from types import SimpleNamespace
from expression import correct_boundary, fast_release, Timing

def boundary(repeat=True, delayed=False):
    chords=[(50,),(53,),(55,60),(64,),(57,62),(61,),(53,),(55,60,64 if repeat else 65),(57,62),(65,)]
    times=[0,1,2,3.875,4,5,6,7,8,9]
    n=np.array([(p,t,1,0) for t,ps in zip(times,chords) for p in ps],dtype=float)
    seconds=np.array([.4*(t-(t>=4)) if t!=3.875 else (1.45 if delayed else .81) for _,t,_,_ in n])
    score=SimpleNamespace(notes=n,bar_starts=np.arange(0.,10.,2.),bar_lengths=np.full(5,2.))
    return score,correct_boundary(score,dict(ref_onset=seconds))

s,fixes=boundary()
assert len(fixes)==1 and s.notes[4,1]==2 and list(s.bar_starts)==[0,2,3,5,7]
assert not boundary(repeat=False)[1] and not boundary(delayed=True)[1]
def releases(hold,reps):
    rows=[(p,i/4,.25,0) for i,p in enumerate([72,71,69,71]*reps)]
    by={t:[(p,d,None)] for p,t,d,h in rows}
    seconds=np.arange(len(rows))*.1
    timing=Timing(rows,dict(ref_onset=seconds,ref_offset=seconds+hold*reps),
                  [(t,p,h,d,None,None) for p,t,d,h in rows])
    marks=set()
    fast_release(by,timing,marks)
    return marks
holds=[.1,.09,.06,.04]
assert releases(holds,2)=={(.5,69),(.75,71),(1.5,69),(1.75,71)}
assert not releases(holds,1) and not releases([.098]*4,2)
print('Boundary repair, repeat and timing safeguards, fast releases and legato controls passed.')

import xml.etree.ElementTree as ET
from expression import melody,trills
from refine import listening_notes,score_events

def figure(steps,division):
    root=ET.fromstring(f'<score-partwise><part><measure><attributes><divisions>{division}</divisions></attributes></measure></part></score-partwise>')
    measure=root.find('./part/measure')
    for i,step in enumerate(steps):
        beam='begin' if i%division==0 else 'end' if i%division==division-1 else 'continue'
        measure.append(ET.fromstring(f'<note><pitch><step>{step}</step><octave>4</octave></pitch><duration>1</duration><voice>1</voice><type>16th</type><staff>1</staff><beam number="1">{beam}</beam></note>'))
    by={t:[(p,d,n)] for t,p,h,d,n,_ in score_events(root)}
    return root,by,{n:measure for n in measure.findall('note')}

for repeats in (1,2):
    root,by,owners=figure('GFEF'*repeats,4)
    report={}
    melody(by,owners,report)
    assert report['appoggiaturas']==(2 if repeats==2 else 0)
    played=listening_notes(root)
    assert list(played[:,0])==[67,65,64,65]*repeats
    assert np.isclose(played[:,2].sum(),repeats) and (played[:,2]>0).all()
root,by,owners=figure('FGFGFGEF',8)
realization={}
assert trills(by,owners,realization)==1
assert root.find('.//trill-mark') is not None
played=listening_notes(root,realization)
assert list(played[:,0])==[65,67,65,67,65,67,64,65] and np.isclose(played[:,2].sum(),1)
print('Repeated and isolated turns, grace playback and trill realization passed.')

from autogrid import automatic_grid,held_inner_voices,held_final_chord

def broken_chords(mode="pairs", sustain=True, transpose=0):
    rows=[]
    for j in range(16):
        root=43+transpose+({'pairs':j//2,'single':0,'unpaired':j}[mode] % 6)
        for k,offset in enumerate([0,5,12,17,21,24,21,17]):
            rows.append([root+offset,4*j+k*.5,4 if k==0 else .5,int(k<2)])
    rows.extend([[p+transpose,64,4,int(p==45)] for p in (45,62,69)])
    n=np.array(rows,dtype=float)
    a=n[:,1]*.55
    b=a+.2
    b[0:128:8]=a[0:128:8]+1.92
    if sustain:b[1:128:8]=a[1:128:8]+1.6
    b[128:]+=5
    return SimpleNamespace(notes=n,bar_starts=np.arange(0.,68.,4.),meters=['4/4']*17),dict(ref_onset=a,ref_offset=b)

for transposition in [-5,0,9]:
    s,d=broken_chords(transpose=transposition)
    old=s.notes.copy()
    assert automatic_grid(s,d)['scale']==.5 and np.array_equal(s.notes,old)
    s.notes[:,1:3]/=2
    holds=held_inner_voices(s.notes,d,4,0,14)
    assert len(holds)==16 and np.all(s.notes[1:128:8,2]==1.75)
    assert held_final_chord(s.notes,d,4,0) and np.all(s.notes[128:,2]==4)
for mode in ('single','unpaired'):
    s,d=broken_chords(mode)
    assert automatic_grid(s,d) is None
s,d=broken_chords()
s.meters[-1]='3/4'
assert automatic_grid(s,d) is None
s.notes[:,1:3]/=2
s.notes[6,0]=s.notes[1,0]
assert len(held_inner_voices(s.notes,d,4,0,14))==15 and s.notes[1,2]==.25
s,d=broken_chords(sustain=False)
s.notes[:,1:3]/=2
assert not held_inner_voices(s.notes,d,4,0,14)
d['ref_offset'][-3:]=d['ref_onset'][-3:]+1
assert not held_final_chord(s.notes,d,4,0)
def triple(compound=False):
    n=[]
    for j in range(18):
        for pos,dur in ([(0,1), (1,.5)] if compound else [(0,.5),(.5,1)]):
            for pitch in [38+j%5,64+j%3]:
                n.append([pitch,1.5*j+pos,dur,int(pitch<55)])
    rows=np.array(n,dtype=float)
    return SimpleNamespace(notes=rows,meters=['6/8']*9),dict(ref_onset=rows[:,1]*.62)
a,b=triple()
choice=automatic_grid(a,b)
assert choice['meter']=='3/4' and choice['scale']==2 and choice['pickup']==1
assert not automatic_grid(*triple(True))
print('Automatic pulse choices, mixed meters, ambiguous patterns, inner holds, repeated pitches and final releases passed.')
