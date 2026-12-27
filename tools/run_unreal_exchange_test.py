"""UE 5.8 Win64 合成 FBX 导入与冷开实测。只在全新、短路径、独占目录中运行。"""

import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

if __package__:
    from .run_exchange_test import _stage, require
    from .run_dependency_test import identity
else:
    from run_exchange_test import _stage, require
    from run_dependency_test import identity


CASES = ("gauge", "fps24", "half24", "fps30", "zero24", "dense24", "dense30", "at30", "halfAt30")
TESTS = Path(__file__).resolve().parents[1]/"tests"


def write(path, data):
    with path.open("x", encoding="utf8") as stream:
        json.dump(data, stream, allow_nan=False)


def prepare(engine, ut, project):
    lab = project.parent
    (lab/"Content").mkdir()
    (lab/"Config").mkdir()
    with (lab/"Config/DefaultEngine.ini").open("x", encoding="utf8") as f:
        f.write("[SystemSettings]\nInterchange.FeatureFlags.Import.FBX=False\n"
                "[/Script/EngineSettings.GameMapsSettings]\nEditorStartupMap=/Engine/Maps/Entry\n")
    enabled = ("PythonScriptPlugin EditorScriptingUtilities AnimationAssistantToolset EditorToolset "
               "SequencerScripting ControlRig UnrealToolsReadback GeometryScripting")
    disabled = "Aura CascLiveLink UdpMessaging TcpMessaging Fab"
    plugins = [dict(Name=n, Enabled=True) for n in enabled.split()]
    plugins.extend(dict(Name=n, Enabled=False) for n in disabled.split())
    write(project, dict(FileVersion=3, EngineAssociation="5.8", Plugins=plugins))
    plugin = "UnrealToolsReadback"
    shutil.copytree(ut/"Plugins"/plugin, lab/"Plugins"/plugin,
                    ignore=shutil.ignore_patterns("Binaries", "Intermediate", "Saved"))
    build = [engine/"Binaries/ThirdParty/DotNet/10.0/win-x64/dotnet.exe",
             engine/"Binaries/DotNET/UnrealBuildTool/UnrealBuildTool.dll",
             "UnrealEditor", "Win64", "Development", f"-Project={project}",
             "-NoEngineChanges", "-NoHotReloadFromIDE", "-MaxParallelActions=2", "-NoUBA"]
    with (lab/"build.log").open("xb") as log:
        subprocess.run(build, cwd=lab, stdout=log, stderr=subprocess.STDOUT, check=True)


def manifest(project):
    content = project.parent/"Content"
    result = {}
    for path in content.rglob("*"):
        require(not path.is_symlink() and path.resolve() == path, "unexpected link")
        if path.is_file():
            require(path.is_relative_to(content/"BTExchange") and path.suffix in (".uasset", ".ubulk", ".uexp"),
                    f"unexpected package {path.name}")
            result[path.relative_to(content).as_posix()] = identity(path)
    return result


def receive(engine, ut, project, source, out, phase, cases=CASES):
    require(phase in ("import", "cold"), "unknown phase")
    out.mkdir()
    data = json.loads((source/"export.json").read_bytes())
    require(data["ok"] and data["source_preserved"] and data["format"] == "FBX", "source check failed")
    digests = {}
    for key, row in data["cases"].items():
        require(key in CASES[:7] and identity(source/"assets"/(key+".fbx")) == row["file"], "FBX changed")
        digests[key] = row["file"]["sha256"]
    config = dict(project=str(project), ut=str(ut), folder=str(source), out=str(out),
                  phase=phase, cases=cases, digests=digests)
    write(out/"config.json", config)
    args = [engine/"Binaries/Win64/UnrealEditor-Cmd.exe", project,
            "-unattended", "-nop4", "-NoSound", "-RenderOffscreen", "-NoSplash", "-ResX=800", "-ResY=600",
            "-NoVSync", "-corelimit=4", "-NoLiveCoding", "-NoAutoSave", "-NoAnalytics", "-NoMessaging",
            "-NoRestoreOpenAssetTabs", "-NoAssetRegistryCache", "-ExecCmds=t.MaxFPS 35",
            "-ExecutePythonScript="+str(TESTS/"unreal_receiver.py"), "-abslog="+str(out/"editor.log")]
    with (out/"console.log").open("xb") as stream:
        proc = subprocess.Popen(args, cwd=project.parent, env=dict(os.environ, BT_UE_CASE=json.dumps(config)),
                                stdout=stream, stderr=subprocess.STDOUT)
        write(out/"pid.json", proc.pid)
        code = proc.wait()
    write(out/"exit.json", code)
    require(code == 0 and (out/"done.json").exists() and not (out/"error.json").exists(),
            f"Inspect {out} before continuing")
    result = json.loads((out/"done.json").read_bytes())
    require(result["pid"] == proc.pid and result["phase"] == phase and result["cases"] == list(cases),
            "UE receipt mismatch")
    files = manifest(project)
    require(sum(k.endswith(".uasset") for k in files) == 3*len(cases)-2, "package count")
    write(out/"files.json", files)
    return files


def run(blender, engine, ut, lab):
    engine, ut, blender = [Path(p).resolve(strict=True) for p in (engine, ut, blender)]
    lab = Path(lab).resolve()
    require(sys.platform == "win32" and len(str(lab)) < 60 and lab.is_absolute(), "use a short Win64 path")
    version = json.loads((engine/"Build/Build.version").read_text(encoding="utf-8-sig"))
    require([version[k] for k in ("MajorVersion", "MinorVersion", "PatchVersion")] == [5, 8, 4], "UE 5.8.4 only")
    lab.mkdir()
    project, source = lab/"BTExchange.uproject", lab/"source"
    prepare(engine, ut, project)
    (source/"assets").mkdir(parents=True)
    # 与上一批共用同一份合成标尺、两骨角色和时间表。这里只运行 Blender。
    _stage(blender, source, "export", "FBX", 1, 600, variant="CASCADEUR")
    before = receive(engine, ut, project, source, lab/"import", "import")
    after = receive(engine, ut, project, source, lab/"cold", "cold")
    require(before == after, "cold read changed a package")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ("blender", "engine", "ut", "lab"):
        parser.add_argument(arg)
    run(**vars(parser.parse_args()))
