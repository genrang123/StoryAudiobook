from pathlib import Path
import sys

root = Path(SPECPATH).parent
source = root / "src"
# Imports resolve from the package root even before Analysis reads pathex.
sys.path.insert(0, str(source))

# tts_worker.py is never imported: the user's model interpreter runs it, so ship it as data.
a = Analysis(
    [str(source / "story_audiobook" / "__main__.py")],
    pathex=[str(source)],
    datas=[(str(source / "story_audiobook" / "tts_worker.py"), "story_audiobook")],
    excludes=["tkinter"],
)
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, a.binaries, a.datas, [], name="StoryAudiobook", console=False)
