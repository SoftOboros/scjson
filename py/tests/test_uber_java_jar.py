"""Check that Java parity runs target the artifact built from the current POM.

Agent Name: python-uber-java-tests
Part of the scjson project.
Developed by Softoboros Technology Inc.
Licensed under the BSD 1-Clause License.
"""

import pytest

import uber_test


def test_java_command_uses_current_project_not_dependency_or_old_jar(tmp_path):
    """Select only the project coordinates, even with stale files present."""
    (tmp_path / "pom.xml").write_text(
        '<project xmlns="http://maven.apache.org/POM/4.0.0">'
        '<parent><version>1</version></parent>'
        '<artifactId>scjson</artifactId><version>7.1-SNAPSHOT</version></project>'
    )
    target = tmp_path / "target"
    target.mkdir()
    for stem in ("original-scjson-7.1-SNAPSHOT", "scjson-0.3.3-SNAPSHOT", "scjson-7.1-SNAPSHOT-tests"):
        (target / f"{stem}.jar").touch()
    assert not uber_test._java_command(tmp_path)
    jar = target / "scjson-7.1-SNAPSHOT.jar"
    jar.touch()
    assert uber_test._java_command(tmp_path) == ["java", "-cp", str(jar), "com.softobros.ScjsonCli"]


@pytest.mark.parametrize("version", ["", "<version>1</version><version>2</version>"])
def test_java_command_rejects_missing_or_ambiguous_version(tmp_path, version):
    """Never guess when project coordinates cannot identify one artifact."""
    (tmp_path / "pom.xml").write_text(f"<project><artifactId>scjson</artifactId>{version}</project>")
    (tmp_path / "target").mkdir()
    (tmp_path / "target/scjson-1.jar").touch()
    assert not uber_test._java_command(tmp_path)


def test_requested_java_fails_if_unbuilt(tmp_path, monkeypatch):
    """An explicitly requested comparison must never silently skip Java."""
    (tmp_path / "single.scxml").write_text('<scxml xmlns="http://www.w3.org/2005/07/scxml"/>')
    monkeypatch.setitem(uber_test.LANG_CMDS, "java", [])
    with pytest.raises(SystemExit, match="unavailable"):
        uber_test.main(tmp_path / "out", "java", corpus_root=tmp_path)
