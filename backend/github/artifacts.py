import io
import math
import stat
from pathlib import PurePosixPath
from xml.etree.ElementTree import ParseError
from zipfile import BadZipFile, ZipFile

from defusedxml.common import DefusedXmlException
from defusedxml.ElementTree import fromstring

from backend.github.client import GitHubError

MAX_XML = 4 * 1024 * 1024
MAX_CASES = 5000


def local_name(tag):
    return tag.rsplit("}", 1)[-1]


def junit_tests(archive):
    tests = []
    try:
        with ZipFile(io.BytesIO(archive)) as bundle:
            members = bundle.infolist()
            if len(members) > 500:
                raise GitHubError("artifact_too_many_files")
            xml_bytes = 0
            for member in members:
                name = member.filename.replace("\\", "/")
                path = PurePosixPath(name)
                if (
                    path.is_absolute()
                    or ".." in path.parts
                    or ":" in name
                    or stat.S_ISLNK(member.external_attr >> 16)
                    or member.flag_bits & 1
                ):
                    raise GitHubError("unsafe_test_artifact_member")
                if member.is_dir() or not member.filename.lower().endswith(".xml"):
                    continue
                remaining = MAX_XML - xml_bytes
                if member.file_size > remaining:
                    raise GitHubError("artifact_xml_too_large")
                with bundle.open(member) as content:
                    document = content.read(remaining + 1)
                xml_bytes += len(document)
                if xml_bytes > MAX_XML:
                    raise GitHubError("artifact_xml_too_large")
                try:
                    root = fromstring(document, forbid_dtd=True)
                except ParseError:
                    continue
                if local_name(root.tag) not in {"testsuite", "testsuites"}:
                    continue
                for case in root.iter():
                    if local_name(case.tag) != "testcase":
                        continue
                    if len(tests) >= MAX_CASES:
                        raise GitHubError("artifact_too_many_tests")
                    name = case.get("name")
                    classname = case.get("classname") or ""
                    if not name or len(name) > 256 or len(classname) > 256:
                        continue
                    flags = {local_name(child.tag) for child in case}
                    outcome = next(
                        (
                            value
                            for tag, value in (
                                ("error", "error"),
                                ("failure", "failed"),
                                ("skipped", "skipped"),
                            )
                            if tag in flags
                        ),
                        "passed",
                    )
                    try:
                        elapsed = float(case.get("time", "nan")) * 1000
                        duration = (
                            round(elapsed)
                            if math.isfinite(elapsed) and 0 <= elapsed <= 2147483647
                            else None
                        )
                    except ValueError:
                        duration = None
                    tests.append((classname, name, outcome, duration))
    except (BadZipFile, DefusedXmlException, RuntimeError, NotImplementedError, OSError):
        raise GitHubError("invalid_test_artifact") from None
    return tests
