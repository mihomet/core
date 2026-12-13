#!/usr/bin/env python3
"""Offline contract checks for the isolated stage9 fixture packaging/source."""
from __future__ import annotations
import pathlib
import unittest
import xml.etree.ElementTree as ET

ROOT=pathlib.Path(__file__).resolve().parents[1]
MANIFEST=ROOT/'fixture/src/main/AndroidManifest.xml'
NETWORK=ROOT/'fixture/src/main/res/xml/network_security_config.xml'
JAVA=ROOT/'fixture/src/main/java/org/mihomet/corequalification/stage9/Stage9Instrumentation.java'
ANDROID='http://schemas.android.com/apk/res/android'
A='{'+ANDROID+'}'
PACKAGE='org.mihomet.corequalification.stage9'

class FixtureStaticContractTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.manifest=ET.parse(MANIFEST).getroot()
        cls.application=cls.manifest.find('application')
        cls.instrumentation=cls.manifest.find('instrumentation')
        cls.java=JAVA.read_text(encoding='utf-8')
        cls.network=ET.parse(NETWORK).getroot()

    def test_manifest_is_test_only_isolated_package(self):
        self.assertEqual(self.manifest.get('package'),PACKAGE)
        self.assertIsNotNone(self.application)
        self.assertEqual(self.application.get(A+'testOnly'),'true')
        self.assertEqual(self.application.get(A+'debuggable'),'true')
        self.assertEqual(self.application.get(A+'allowBackup'),'false')
        self.assertEqual(self.application.get(A+'extractNativeLibs'),'true')
        self.assertEqual(self.application.get(A+'usesCleartextTraffic'),'false')

    def test_manifest_has_only_loopback_network_permission(self):
        permissions=self.manifest.findall('uses-permission')
        self.assertEqual([p.get(A+'name') for p in permissions],['android.permission.INTERNET'])
        forbidden={'android.permission.BIND_VPN_SERVICE','android.permission.FOREGROUND_SERVICE','android.permission.RECEIVE_BOOT_COMPLETED'}
        self.assertTrue(forbidden.isdisjoint({p.get(A+'name') for p in permissions}))

    def test_manifest_has_instrumentation_only_no_components_or_launcher(self):
        self.assertIsNotNone(self.instrumentation)
        self.assertEqual(self.instrumentation.get(A+'targetPackage'),PACKAGE)
        self.assertEqual(self.instrumentation.get(A+'name'),'.Stage9Instrumentation')
        for tag in ('activity','activity-alias','service','receiver','provider'):
            self.assertEqual(self.manifest.findall(tag),[],tag)
        self.assertEqual(self.application.findall('activity'),[])

    def test_network_policy_denies_cleartext_except_loopback_domain(self):
        self.assertEqual(self.network.tag,'network-security-config')
        base=self.network.find('base-config')
        self.assertIsNotNone(base)
        self.assertEqual(base.get('cleartextTrafficPermitted'),'false')
        domains=self.network.findall('domain-config')
        self.assertEqual(len(domains),1)
        self.assertEqual(domains[0].get('cleartextTrafficPermitted'),'true')
        domain=domains[0].find('domain')
        self.assertIsNotNone(domain)
        self.assertEqual(domain.text,'127.0.0.1')
        self.assertEqual(domain.get('includeSubdomains'),'false')

    def test_build_and_runtime_receipts_bind_executed_script_sources(self):
        tools=ROOT/'tools'
        probe_builder=(tools/'build_probes.py').read_text(encoding='utf-8')
        apk_builder=(tools/'build_apk.py').read_text(encoding='utf-8')
        avd_runner=(tools/'run_owned_x86_avd.py').read_text(encoding='utf-8')
        device_runner=(tools/'run_device_gate.py').read_text(encoding='utf-8')
        self.assertIn('"builderScriptSha256":sha(pathlib.Path(__file__).resolve())',probe_builder)
        self.assertIn("'apkBuilderScriptSha256':sha(pathlib.Path(__file__).resolve())",apk_builder)
        self.assertIn('runnerScriptSha256',avd_runner)
        self.assertIn('deviceGateScriptSha256',avd_runner)
        self.assertIn('readerScriptSha256',avd_runner)
        self.assertIn('deviceGateScriptSha256',device_runner)
        self.assertIn('readerScriptSha256',device_runner)
        self.assertIn('probeBuilderScriptSha256',apk_builder)

    def test_java_entrypoint_and_cleanup_contract_are_present(self):
        for marker in ('super.onCreate(args);','start();','builder.start();','child.waitFor(DEADLINE_MS','child.destroyForcibly()','return !child.isAlive();','OutputCapture','getApplicationInfo().nativeLibraryDir'):
            self.assertIn(marker,self.java,marker)
        self.assertIn('childReaped',self.java)
        self.assertIn('streamsDrained',self.java)
        self.assertIn('boundedCleanup',self.java)

if __name__=='__main__': unittest.main(verbosity=2)
