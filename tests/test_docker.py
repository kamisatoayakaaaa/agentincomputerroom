"""Docker preparation tests: no real daemon, installer, model or network needed."""
import argparse
import contextlib
import hashlib
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT / "usb_dist"))
import docker_bootstrap as boot
from web_server import create_server


class DockerTests(unittest.TestCase):
    def setUp(self):
        # Helpers are tested without CLI main(), which normally sets UTF-8.
        # Capture their progress output so English Windows console encodings
        # do not replace the intended installer/hash exception under test.
        output = contextlib.redirect_stdout(io.StringIO())
        output.__enter__()
        self.addCleanup(output.__exit__, None, None, None)
        self.temp = tempfile.TemporaryDirectory(prefix="docker 中文 ")
        self.root = Path(self.temp.name)
        self.args = argparse.Namespace(bundle=self.root, cache_dir=self.root / "cache", image_archive=None,
            offline=False, no_install=False, accept_docker_license=False, wait_seconds=1,
            model="fallback", name="agent-test", port=8877, recreate=False, no_browser=True)
        self.status = boot.DockerStatus("docker", True, "linux", "x86_64", 8*boot.GIB, 4)
        self.manifest = {"version":"0.5.0", "tag":"agentincomputerroom:0.5.0", "platform":"linux/amd64",
            "filename":"agentincomputerroom-0.5.0-linux-amd64.tar.gz", "sha256":"a"*64,
            "image_id":"sha256:"+"b"*64, "content_sha256":"c"*64, "size":123}

    def tearDown(self):
        self.temp.cleanup()

    def test_probe_checks_daemon_and_local_endpoint(self):
        info = {"OSType":"linux", "Architecture":"x86_64", "MemTotal":8*boot.GIB, "NCPU":4}
        with patch.dict(os.environ, {}, clear=True), patch.object(boot, "checked", side_effect=[json.dumps("unix:///var/run/docker.sock"),json.dumps(info)]):
            status = boot.probe_docker("docker")
        self.assertTrue(status.ready)
        self.assertEqual(status.memory, 8*boot.GIB)

    def test_remote_daemon_is_rejected_without_connecting(self):
        with patch.dict(os.environ, {"DOCKER_HOST":"ssh://remote.example"}, clear=True), patch.object(boot, "checked") as check:
            status = boot.probe_docker("docker")
        self.assertFalse(status.ready)
        self.assertIn("远程", status.error)
        check.assert_not_called()

    def test_missing_and_stopped_daemon_are_not_ready(self):
        with patch.object(boot, "find_cli", return_value=None):
            self.assertFalse(boot.probe_docker().ready)
        with patch.dict(os.environ, {}, clear=True), patch.object(boot, "checked", side_effect=boot.SetupError("cannot connect")):
            self.assertIn("cannot connect", boot.probe_docker("docker").error)

    def test_ready_docker_does_not_install_or_start_desktop(self):
        with patch.object(boot, "probe_docker", return_value=self.status), patch.object(boot, "download_verified") as download, patch.object(boot.subprocess, "Popen") as spawn:
            self.assertIs(boot.ensure_docker(self.args), self.status)
        download.assert_not_called()
        spawn.assert_not_called()

    def test_offline_missing_docker_never_downloads(self):
        self.args.offline = True
        with patch.object(boot, "probe_docker", return_value=boot.DockerStatus(error="missing")), patch.object(boot, "find_desktop", return_value=None), patch.object(boot, "download_verified") as download:
            with self.assertRaises(boot.SetupError):
                boot.ensure_docker(self.args)
        download.assert_not_called()

    def test_missing_wsl_stops_before_install(self):
        with patch.object(boot, "probe_docker", return_value=boot.DockerStatus()), patch.object(boot, "find_desktop", return_value=None), patch.object(boot, "windows_requirements", side_effect=boot.SetupError("WSL required")), patch.object(boot, "download_verified") as download:
            with self.assertRaisesRegex(boot.SetupError, "WSL"):
                boot.ensure_docker(self.args)
        download.assert_not_called()

    def test_installer_is_verified_and_license_is_not_implicitly_accepted(self):
        desktop = self.root / "Docker Desktop.exe"
        with patch.object(boot, "probe_docker", side_effect=[boot.DockerStatus(), self.status]), patch.object(boot, "find_desktop", side_effect=[None, desktop]), patch.object(boot, "windows_requirements"), patch.object(boot, "download_verified") as download, patch.object(boot, "run", return_value=subprocess.CompletedProcess([],0,"")) as run, patch.object(boot.subprocess, "Popen"):
            boot.ensure_docker(self.args)
        self.assertEqual(download.call_args.args[2:], (boot.INSTALLER["sha256"],boot.INSTALLER["size"]))
        command = run.call_args.args[0]
        self.assertIn("--user", command)
        self.assertIn("--backend=wsl-2", command)
        self.assertNotIn("--accept-license", command)

    def test_installer_checksum_failure_does_not_execute(self):
        with patch.object(boot, "probe_docker", return_value=boot.DockerStatus()), patch.object(boot, "find_desktop", return_value=None), patch.object(boot, "windows_requirements"), patch.object(boot, "download_verified", side_effect=ValueError("SHA mismatch")), patch.object(boot, "run") as run:
            with self.assertRaisesRegex(ValueError, "SHA"):
                boot.ensure_docker(self.args)
        run.assert_not_called()

    def test_reboot_required_does_not_start_desktop(self):
        with patch.object(boot, "probe_docker", return_value=boot.DockerStatus()), patch.object(boot, "find_desktop", return_value=None), patch.object(boot, "windows_requirements"), patch.object(boot, "download_verified"), patch.object(boot, "run", return_value=subprocess.CompletedProcess([],3010,"")), patch.object(boot.subprocess, "Popen") as spawn:
            with self.assertRaisesRegex(boot.SetupError, "重启"):
                boot.ensure_docker(self.args)
        spawn.assert_not_called()

    def test_manifest_rejects_path_traversal_wrong_version_and_digest(self):
        self.assertEqual(boot.validate_manifest(self.manifest,"0.5.0"),self.manifest)
        for field,value in (("filename","../image.tar.gz"),("version","0.4.0"),("tag","other:latest"),("platform","linux/arm64"),("size",True),("sha256","x"*64),("content_sha256","invalid"),("image_id","missing")):
            with self.subTest(field=field), self.assertRaises(boot.SetupError):
                boot.validate_manifest(dict(self.manifest, **{field:value}),"0.5.0")

    def test_offline_manifest_does_not_access_network(self):
        self.args.offline = True
        with patch.object(boot.urllib.request, "urlopen") as request:
            with self.assertRaises(boot.SetupError):
                boot.load_manifest(self.args,"0.5.0")
            folder = self.args.cache_dir / "0.5.0"
            folder.mkdir(parents=True)
            (folder/"docker-image.json").write_text(json.dumps(self.manifest),encoding="utf-8")
            self.assertEqual(boot.load_manifest(self.args,"0.5.0"),self.manifest)
        request.assert_not_called()

    def test_local_archive_must_match_hash_before_load(self):
        path = self.root/"image.tar.gz"
        path.write_bytes(b"image fixture")
        self.args.image_archive = path
        manifest = dict(self.manifest,size=path.stat().st_size,sha256=hashlib.sha256(path.read_bytes()).hexdigest())
        self.assertEqual(boot.image_archive(self.args,manifest),path)
        path.write_bytes(b"modified")
        with self.assertRaises(boot.SetupError):
            boot.image_archive(self.args,manifest)

    def test_matching_image_skips_download_and_load(self):
        image = {"Id":self.manifest["image_id"],"Os":"linux","Architecture":"amd64"}
        self.manifest["content_sha256"] = boot.image_fingerprint(image)
        with patch.object(boot, "inspect", return_value=image), patch.object(boot, "image_archive") as archive, patch.object(boot, "checked") as check:
            boot.ensure_image(self.args,self.status,self.manifest)
        archive.assert_not_called()
        check.assert_not_called()

    def test_imported_image_content_is_verified(self):
        with patch.object(boot, "inspect", side_effect=[None,{"Id":"wrong"}]), patch.object(boot, "image_archive", return_value=self.root/"image.tar.gz"), patch.object(boot, "checked"):
            with self.assertRaisesRegex(boot.SetupError,"内容"):
                boot.ensure_image(self.args,self.status,self.manifest)

    def test_image_fingerprint_is_portable_and_covers_layers_and_entrypoint(self):
        first = {"Id":"classic-id","Os":"linux","Architecture":"amd64", "RootFS":{"Type":"layers","Layers":["sha256:abc"]}, "Config":{"Entrypoint":["python","app.py"],"Cmd":None}}
        second = dict(first,Id="containerd-index-id",Config={"Entrypoint":["python","app.py"],"Cmd":[]})
        self.assertEqual(boot.image_fingerprint(first),boot.image_fingerprint(second))
        second["RootFS"]={"Type":"layers","Layers":["sha256:changed"]}
        self.assertNotEqual(boot.image_fingerprint(first),boot.image_fingerprint(second))
        second = dict(first,Config={"Entrypoint":["other"]})
        self.assertNotEqual(boot.image_fingerprint(first),boot.image_fingerprint(second))

    def test_offline_missing_model_does_not_download(self):
        self.args.offline=True
        with patch.object(boot,"download_models") as download:
            with self.assertRaises(boot.SetupError):
                boot.ensure_model(self.args)
        download.assert_not_called()

    def test_platform_and_memory_are_checked(self):
        self.assertEqual(boot.resources(self.status,"fallback"),4*boot.GIB)
        for system,arch,memory in (("windows","amd64",8*boot.GIB),("linux","aarch64",8*boot.GIB),("linux","amd64",2*boot.GIB)):
            with self.subTest(system=system,arch=arch,memory=memory), self.assertRaises(boot.SetupError):
                boot.resources(boot.DockerStatus("docker",True,system,arch,memory,4),"fallback")

    def test_network_must_be_owned_and_allow_desktop_port_publishing(self):
        for record in ({"Labels":None,"Internal":False},{"Labels":{boot.OWNER_LABEL:"me"},"Internal":True}):
            with patch.object(boot,"inspect",return_value=record), patch.object(boot,"checked") as check:
                with self.assertRaises(boot.SetupError):
                    boot.ensure_owned_resource("docker","network","test","me")
                check.assert_not_called()

    def test_container_has_only_loopback_port_and_scoped_mounts(self):
        command=boot.container_command(self.args,self.status,self.manifest,"owner","fp",self.root/"config.json",4*boot.GIB)
        self.assertEqual(command[command.index("--publish")+1],"127.0.0.1:8877:8877")
        self.assertIn("--read-only",command)
        self.assertIn("--cap-drop=ALL",command)
        self.assertNotIn("--privileged",command)
        self.assertEqual(command[command.index("--network")+1],"agent-test-local")
        mounts=[command[i+1] for i,value in enumerate(command) if value=="--mount"]
        self.assertEqual(len(mounts),3)
        self.assertTrue(any("target=/app/models/" + boot.MODELS["fallback"]["filename"] + ",readonly" in m for m in mounts))
        self.assertFalse(any(boot.MODELS["primary"]["filename"] in m for m in mounts))
        self.assertFalse(any("docker.sock" in m for m in mounts))

    def test_unowned_container_is_not_replaced(self):
        (self.root/"config.json").write_text((PROJECT/"usb_dist/config.json").read_text(encoding="utf-8"),encoding="utf-8")
        self.args.recreate=True
        with patch.object(boot,"inspect",return_value={"Config":{"Labels":{boot.OWNER_LABEL:"other"}}}), patch.object(boot,"checked") as check:
            with self.assertRaisesRegex(boot.SetupError,"不属于"):
                boot.start_container(self.args,self.status,self.manifest,4*boot.GIB)
        check.assert_not_called()

    def test_check_is_read_only(self):
        with patch.object(boot,"probe_docker",return_value=self.status), patch.object(boot,"ensure_docker") as prepare, contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(boot.main(["--check","--cache-dir",str(self.root/"new")]),0)
        prepare.assert_not_called()
        self.assertFalse((self.root/"new").exists())

    def test_cli_help_uses_utf8_without_docker_or_dependencies(self):
        result = subprocess.run([sys.executable,"-I","-S",str(PROJECT/"usb_dist/docker_bootstrap.py"),"--help"],capture_output=True,timeout=10)
        self.assertEqual(result.returncode,0,result.stderr.decode("utf-8","replace"))
        self.assertIn("检测",result.stdout.decode("utf-8"))

    def test_container_bind_is_rejected_on_normal_host(self):
        with patch.dict(os.environ,{"JAVA_AGENT_CONTAINER":"0"}):
            with self.assertRaises(ValueError):
                create_server(None,0,container=True)

    def test_subprocess_timeout_is_actionable(self):
        with patch.object(boot.subprocess,"run",side_effect=subprocess.TimeoutExpired("docker",5)):
            with self.assertRaises(boot.SetupError):
                boot.run(["docker","info"],5)


if __name__ == "__main__":
    unittest.main(verbosity=2)
