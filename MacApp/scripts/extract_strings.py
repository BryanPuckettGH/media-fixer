#!/usr/bin/env python3
"""extract_strings.py <stringsdata dir> [<json out>]

Rebuilds MacApp/Resources/en.lproj/Localizable.strings and InfoPlist.strings from the
strings the Swift compiler finds (SwiftUI Text/Button/Label literals and String(localized:)),
and optionally writes a JSON list for a translator.

    rm -rf "$SCRATCH/strdata"; touch MacApp/Sources/*/*.swift
    swift build --package-path MacApp --scratch-path "$SCRATCH/build-app" \
        -Xswiftc -emit-localized-strings -Xswiftc -emit-localized-strings-path -Xswiftc "$SCRATCH/strdata"
    python3 MacApp/scripts/extract_strings.py "$SCRATCH/strdata" "$SCRATCH/strings.json"

(touch first: an incremental build only writes .stringsdata for the files it recompiles.)
"""
import json,glob,re,os,plistlib,sys
STRDATA=sys.argv[1]; JSON_OUT=sys.argv[2] if len(sys.argv)>2 else None
R=os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
order=[];info={}
for f in sorted(glob.glob(os.path.join(STRDATA,'*.stringsdata'))):
    d=json.load(open(f))
    src=d['source'].split('/Sources/')[-1]
    for t,v in d.get('tables',{}).items():
        for e in sorted(v,key=lambda e:e['location']['startingLine']):
            k=e['key']
            if not re.search(r'[A-Za-z]',k): continue
            if k not in info: info[k]={'files':[]}; order.append(k)
            loc=f"{src}:{e['location']['startingLine']}"
            if loc not in info[k]['files']: info[k]['files'].append(loc)
def esc(s): return s.replace('\\','\\\\').replace('"','\\"').replace('\n','\\n').replace('\t','\\t')
out=['/* Media Fixer: English strings. Keys are the English text the app shows.',
     '   Generated from the Swift sources (swiftc -emit-localized-strings); %@ and %lld are filled in by the app. */','']
cur=None
for k in order:
    fl=info[k]['files'][0].split(':')[0]
    if fl!=cur: out.append(f'/* {fl} */'); cur=fl
    out.append(f'"{esc(k)}" = "{esc(k)}";')
os.makedirs(R+'/Resources/en.lproj',exist_ok=True)
open(R+'/Resources/en.lproj/Localizable.strings','w').write('\n'.join(out)+'\n')
# InfoPlist strings
pl=plistlib.load(open(R+'/Packaging/Info.plist','rb'))
ikeys=['CFBundleDisplayName','CFBundleName','NSHumanReadableCopyright','NSLocalNetworkUsageDescription','NSDesktopFolderUsageDescription',
       'NSDocumentsFolderUsageDescription','NSDownloadsFolderUsageDescription','NSNetworkVolumesUsageDescription','NSRemovableVolumesUsageDescription']
io=['/* Media Fixer: Info.plist text shown by macOS (app name, privacy prompts). */','']
for k in ikeys: io.append(f'"{k}" = "{esc(pl[k])}";')
open(R+'/Resources/en.lproj/InfoPlist.strings','w').write('\n'.join(io)+'\n')
items=[]
for k in order:
    ph=re.findall(r'%(?:\d+\$)?(?:lld|ld|d|@|lf|f|%)',k)
    items.append({'table':'Localizable','key':k,'english':k,'placeholders':[p for p in ph if p!='%%'],'where':info[k]['files']})
for k in ikeys: items.append({'table':'InfoPlist','key':k,'english':pl[k],'placeholders':[],'where':['Packaging/Info.plist']})
doc={'app':'Media Fixer','source_language':'en','target_language':'es',
     'audience':'Spanish speakers in South Florida: neutral Latin American Spanish, tú, warm and plain, not technical.',
     'notes':['Keys are the English text. Translate "english" into "spanish"; keep every placeholder (%@ = text or a formatted number, %lld = a whole number) in the same order unless you use positional forms like %1$@ / %2$lld.',
              'Keep product and service names as they are: Media Fixer, Plex, Jellyfin, Emby, Kodi, Infuse, TMDB, IMDb, TVmaze, ffprobe, FFmpeg, Finder. For macOS features use the names macOS itself uses in Spanish (Papelera for Trash, Llavero for Keychain, Ajustes for Settings).',
              'Button and menu titles use Title Case in English; in Spanish use sentence case (only the first word capitalized).',
              'Strings ending in "…" open a dialog or ask for more; keep the "…".',
              'Singular and plural are separate keys (for example "Added 1 movie to your library." and "Added %@ movies to your library.").',
              'Messages that come from the Python engine are not in this list and stay in English.', 'Put the Spanish files in MacApp/Resources/es.lproj/Localizable.strings and InfoPlist.strings (same keys as en.lproj).'],
     'count':len(items),'strings':items}
if JSON_OUT: json.dump(doc,open(JSON_OUT,'w'),ensure_ascii=False,indent=1)
print(len(order),'Localizable keys;',len(ikeys),'InfoPlist keys')
