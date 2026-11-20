import unittest
from pathlib import Path

from inspect_probe_processes import (
    classify_processes,
    extract_isolated_services,
    parse_processes,
)


FIXTURES = Path(__file__).parent / "fixtures"


class ProcessParserTests(unittest.TestCase):
    def test_parses_android_toybox_ps_rows(self):
        text = (
            "USER UID PID PPID NAME\n"
            "u0_a21 10021 1200 500 dev.geckowebview.externalhost\n"
            "u0_i4 99004 1300 1 dev.geckowebview.externalhost:isolatedTab_disable_art_image_0\n"
        )
        self.assertEqual(parse_processes(text), [
            {"user": "u0_a21", "uid": 10021, "pid": 1200, "ppid": 500,
             "name": "dev.geckowebview.externalhost"},
            {"user": "u0_i4", "uid": 99004, "pid": 1300, "ppid": 1,
             "name": "dev.geckowebview.externalhost:isolatedTab_disable_art_image_0"},
        ])

    def test_rejects_unexpected_ps_header(self):
        with self.assertRaisesRegex(RuntimeError, "Unexpected ps output header"):
            parse_processes("UID PID NAME\n10021 1200 dev.geckowebview.externalhost\n")

    def test_attributes_isolated_child_to_client_package(self):
        package = "dev.geckowebview.externalhost"
        processes = [
            {"uid": 10021, "pid": 1200, "ppid": 500, "name": package},
            {"uid": 99004, "pid": 1300, "ppid": 1, "name": "provider:isolatedTab"},
            {"uid": 99005, "pid": 1400, "ppid": 1, "name": "unrelated:isolatedTab"},
        ]
        service_dump = """
  * ServiceRecord{abc u0 dev.geckowebview.externalhost/org.mozilla.gecko.process.GeckoChildProcessServices$isolatedTab0:id}
    packageName=dev.geckowebview.externalhost
    app=ProcessRecord{abc 1300:provider:isolatedTab/u0a21i4}
    isolationHostProc=ProcessRecord{abc 1300:provider:isolatedTab/u0a21i4}
    recentCallingPackage=dev.geckowebview.externalhost
    recentCallingUid=10021
"""
        related, isolated = classify_processes(package, 10021, processes, service_dump)
        self.assertEqual(len(related), 2)
        self.assertEqual([process["pid"] for process in isolated], [1300])
        self.assertEqual(isolated[0]["matchesHostAppUid"], False)
        self.assertEqual(isolated[0]["isolatedUidRange"], True)
        self.assertEqual(isolated[0]["attributedToClient"], True)
        self.assertEqual(related[0]["matchesHostAppUid"], True)

    def test_recognizes_isolated_uid_in_secondary_android_user(self):
        package = "dev.geckowebview.externalhost"
        process = {"uid": 1_099_004, "pid": 1300, "ppid": 1, "name": "provider:isolatedTab"}
        dump = (
            "* ServiceRecord{abc u0 " + package
            + "/org.mozilla.gecko.process.GeckoChildProcessServices$isolatedTab0:id}\n"
            + "  packageName=" + package + "\n"
            + "  app=ProcessRecord{abc 1300:provider:isolatedTab/u10a21i4}\n"
            + "  recentCallingPackage=" + package + "\n"
            + "  recentCallingUid=110021\n"
        )
        _, isolated = classify_processes(package, 110021, [process], dump)
        self.assertEqual(len(isolated), 1)

    def test_extracts_real_activity_manager_service_fixture(self):
        package = "dev.geckowebview.externalhostb"
        dump = (FIXTURES / "service-sample-b.txt").read_text()
        services = extract_isolated_services(dump, package)
        self.assertEqual(len(services), 3)
        self.assertEqual(
            {process["pid"] for service in services for process in service["processes"]},
            {15873, 15938, 16025},
        )
        self.assertTrue(all(service["packageName"] == package for service in services))
        self.assertTrue(all(service["recentCallingPackage"] == package for service in services))
        self.assertTrue(all(service["recentCallingUid"] == 10023 for service in services))

    def test_cross_references_provider_named_children_by_pid(self):
        package = "dev.geckowebview.externalhostb"
        process_rows = (FIXTURES / "process-sample.txt").read_text()
        processes = parse_processes("USER UID PID PPID NAME\n" + process_rows)
        processes.append({"user": "u0_i9015", "uid": 99015, "pid": 16099, "ppid": 173,
                          "name": "unrelated:isolatedTab"})
        services = (FIXTURES / "service-sample-b.txt").read_text()
        related, isolated = classify_processes(package, 10023, processes, services)
        self.assertEqual({process["pid"] for process in isolated}, {15873, 15938, 16025})
        self.assertEqual(len(related), 4)
        self.assertTrue(all(process["isolatedUidRange"] for process in isolated))
        self.assertTrue(all(process["attributedToClient"] for process in isolated))
        self.assertTrue(all("engineprobe:isolatedTab" in process["serviceProcessName"]
                            for process in isolated))
        self.assertTrue(all("engineprobe:isolatedTab" in process["name"] for process in isolated))


if __name__ == "__main__":
    unittest.main()
