#!/usr/bin/env python3
"""Package a test-only socket owner and a distinct-UID Android Go test caller."""
from pathlib import Path
import hashlib
import json
import os
import subprocess
import sys
import zipfile

HERE = Path(__file__).resolve().parent
SDK = Path(os.environ.get('ANDROID_HOME', Path.home() / 'Android/Sdk'))
TOOLS = SDK / 'build-tools/35.0.0'
JAR = SDK / 'platforms/android-35/android.jar'
BASE = 'org.mihomet.uidcheck'


def sha(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def build(test, output):
    output.mkdir(parents=True, exist_ok=False)
    classes, dex = output / 'classes', output / 'dex'
    classes.mkdir()
    dex.mkdir()
    source = HERE / 'FlowCheck.java'
    commands = []

    def run(*argv):
        commands.append(list(map(str, argv)))
        subprocess.run(argv, check=True, timeout=90)

    run('javac', '-source', '8', '-target', '8', '-cp', JAR, '-d', classes, source)
    run(TOOLS / 'd8', '--lib', JAR, '--min-api', '26', '--output', dex, *classes.rglob('*.class'))
    inputs = {'source': sha(source), 'test': sha(test), 'builder': sha(Path(__file__))}
    for role in ('owner', 'caller'):
        pkg = BASE + '.' + role
        work = output / role
        work.mkdir()
        manifest = work / 'AndroidManifest.xml'
        manifest.write_text(f'''<manifest xmlns:android="http://schemas.android.com/apk/res/android" package="{pkg}">
  <uses-permission android:name="android.permission.INTERNET"/>
  <application android:debuggable="true" android:extractNativeLibs="true" android:testOnly="true" android:allowBackup="false"/>
  <instrumentation android:name="{BASE}.FlowCheck" android:targetPackage="{pkg}"/>
</manifest>''')
        base, aligned, apk = work / 'unsigned.apk', work / 'aligned.apk', output / (role + '.apk')
        run(TOOLS / 'aapt2', 'link', '-o', base, '-I', JAR, '--manifest', manifest,
            '--min-sdk-version', '26', '--target-sdk-version', '35', '--version-code', '1')
        native = 'lib/x86_64/libuidtest.so'
        with zipfile.ZipFile(base, 'a') as archive:
            archive.write(dex / 'classes.dex', 'classes.dex')
            if role == 'caller':
                archive.write(test, native)
        run(TOOLS / 'zipalign', '-P', '16', '4', base, aligned)
        run(TOOLS / 'apksigner', 'sign', '--ks', Path.home() / '.android/debug.keystore',
            '--ks-key-alias', 'androiddebugkey', '--ks-pass', 'pass:android', '--key-pass', 'pass:android',
            '--out', apk, aligned)
        run(TOOLS / 'apksigner', 'verify', '--verbose', '--print-certs', apk)
        with zipfile.ZipFile(apk) as archive:
            if role == 'caller':
                assert hashlib.sha256(archive.read(native)).hexdigest() == inputs['test']
            else:
                assert native not in archive.namelist()
        inputs[role] = sha(apk)
    (output / 'build.json').write_text(json.dumps(dict(inputs=inputs, commands=commands), indent=2) + '\n')
    print(inputs)


if __name__ == '__main__':
    build(Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve())
