"""Convert an OSM XML extract into offline, north-up map layers.
Usage: python build_campus.py whut.osm
Source: https://api.openstreetmap.org/api/0.6/map?bbox=114.319,30.503,114.353,30.529
"""
import json
import sys
from collections import defaultdict
from pathlib import Path
import xml.etree.ElementTree as ET

root = ET.parse(sys.argv[1]).getroot()
nodes = {n.get('id'): (round((float(n.get('lon'))-114.328)*96000),
                       round((30.522-float(n.get('lat')))*111000))
         for n in root.findall('node')}
areas = {
    'jh': (900, 649, .76, ['武汉理工大学鉴湖校区']),
    'mf': (1745, 25, .45, ['武汉理工大学西院校区','武汉理工大学马房山校区东院']),
    'nh': (-10, 1210, .395, ['武汉理工大学南湖校区']),
}
layers = {key: defaultdict(list) for key in areas}
for way in root.findall('way'):
    tags = {t.get('k'): t.get('v') for t in way.findall('tag')}
    points = [nodes[n.get('ref')] for n in way.findall('nd')]
    if len(points)<2:
        continue
    road = tags.get('highway')
    for key,(cx,cy,scale,names) in areas.items():
        if tags.get('name') in names and tags.get('amenity')=='university':
            kind = 'boundary'
        elif tags.get('building'):
            kind = 'buildings'
        elif tags.get('natural')=='water' or tags.get('water'):
            kind = 'water'
        elif tags.get('leisure') in ('pitch','track','stadium'):
            kind = 'sport'
        elif tags.get('landuse') in ('grass','forest','meadow') or tags.get('natural') in ('wood','scrub') or tags.get('leisure') in ('garden','park'):
            kind = 'park'
        elif road and tags.get('access')!='private' and road not in ('construction','proposed'):
            kind = ('avenue' if road in ('primary','trunk','secondary','tertiary') else
                    'foot' if road in ('path','steps','footway','cycleway') else 'road')
        else:
            continue
        xy = [(round(400+(x-cx)*scale),round(310+(y-cy)*scale)) for x,y in points]
        if not any(-20<x<820 and -20<y<640 for x,y in xy):
            continue
        layers[key][kind].append('M'+' '.join(f'{x},{y}' for x,y in xy)+('Z' if points[0]==points[-1] else ''))
result = {k:{name:''.join(paths) for name,paths in group.items()} for k,group in layers.items()}
for campus in result.values():
    if not campus.get('boundary'):
        raise ValueError('Missing campus outline')
target = Path(__file__).with_name('public')/'campus-data.js'
target.write_text('// © OpenStreetMap contributors, ODbL 1.0 https://www.openstreetmap.org/copyright\nexport default '+json.dumps(result,indent=2)+'\n',encoding='utf-8')

