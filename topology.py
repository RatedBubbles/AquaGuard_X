"""Fictional competition network. Demands in L/s; lengths and heads in m."""
NODES = [
    dict(id='SRC',name='北部水厂',x=90,y=265,z=12,demand=0,priority=0,type='source'),
    dict(id='A',name='西北居民区',x=223,y=120,z=15,demand=3.4,priority=1,type='home'),
    dict(id='B',name='西区枢纽',x=219,y=279,z=18,demand=4.4,priority=1,type='hub'),
    dict(id='C',name='西南居民区',x=225,y=443,z=16,demand=3.0,priority=1,type='home'),
    dict(id='D',name='科技园区',x=388,y=91,z=20,demand=4.7,priority=2,type='industry'),
    dict(id='E',name='第一人民医院',x=397,y=249,z=19,demand=6.3,priority=6,type='hospital'),
    dict(id='F',name='物流基地',x=388,y=419,z=21,demand=3.5,priority=2,type='industry'),
    dict(id='G',name='北区住宅',x=559,y=112,z=24,demand=3.9,priority=1,type='home'),
    dict(id='H',name='实验中学',x=566,y=268,z=21,demand=5.5,priority=4,type='school'),
    dict(id='I',name='南区住宅',x=557,y=447,z=20,demand=4.5,priority=1,type='home'),
    dict(id='J',name='创业中心',x=733,y=89,z=25,demand=3.7,priority=2,type='industry'),
    dict(id='K',name='文化中心',x=739,y=252,z=23,demand=3.1,priority=2,type='public'),
    dict(id='L',name='第二人民医院',x=736,y=419,z=25,demand=4.7,priority=6,type='hospital'),
    dict(id='M',name='东部居民区',x=901,y=170,z=26,demand=3.6,priority=1,type='home'),
    dict(id='N',name='南站居民区',x=903,y=347,z=24,demand=4.3,priority=1,type='home'),
]
# ID, from, to, length_m, diameter_m
_PIPES = [
 ('P01','SRC','A',320,.36),('P02','SRC','B',290,.38),('P03','SRC','C',360,.33),
 ('P04','A','B',250,.21),('P05','B','C',280,.23),('P06','A','D',280,.25),
 ('P07','B','E',280,.28),('P08','C','F',290,.24),('P09','D','E',250,.20),
 ('P10','E','F',250,.20),('P11','D','G',320,.22),('P12','E','H',290,.25),
 ('P13','F','I',280,.21),('P14','G','H',240,.21),('P15','H','I',280,.22),
 ('P16','G','J',315,.23),('P17','H','K',280,.25),('P18','I','L',300,.21),
 ('P19','J','K',255,.18),('P20','K','L',300,.20),('P21','J','M',300,.22),
 ('P22','K','M',280,.21),('P23','K','N',290,.22),('P24','L','N',285,.23),
 ('P25','M','N',250,.20),('P26','E','G',335,.19),('P27','H','L',345,.19),
]
PIPES=[dict(id=i,a=a,b=b,length=L*5,diameter=round(d*.7,4)) for i,a,b,L,d in _PIPES]
NM={n['id']:n for n in NODES}
PM={p['id']:p for p in PIPES}
SENSORS=['A','B','D','E','G','H','I','K','L','M','N']


JUNCTIONS = tuple(n['id'] for n in NODES if n['id'] != 'SRC')
PIPE_IDS = tuple(p['id'] for p in PIPES)

