"""센터에서 받은 월별 CSV를 올리는 흐름."""
import duckdb
import pandas as pd
import pytest

from src.data_pipeline import SchemaError, classify, connect_readonly, inspect_file
from src.session import new_session, purge_stale


def _export_month_csvs(data_dir, tmp_path, months=("202405", "202406")):
    """시험용 DB에서 센터 다운로드처럼 한 달씩 CSV를 만든다 (BOM, 따옴표 숫자 포함)."""
    con = connect_readonly(data_dir)
    files = []
    for ym in months:
        lc = con.execute("SELECT * FROM tb_local_currency WHERE substr(base_ymd,1,6)=?", [ym]).df()
        bc = con.execute("SELECT * FROM tb_bc_jeju_emd_v02 WHERE base_year_month=?", [ym]).df()
        p1, p2 = tmp_path / f"탐나는전_{ym}.csv", tmp_path / f"카드읍면동_{ym}.csv"
        lc.to_csv(p1, index=False, encoding="utf-8-sig", quoting=1)
        bc.drop(columns=["pt_year", "pt_month", "age", "sex"]).to_csv(p2, index=False, encoding="utf-8")
        files += [p1, p2]
    con.close()
    return files


def test_inspect_and_classify(data_dir, tmp_path):
    d, _ = data_dir
    files = _export_month_csvs(d, tmp_path)
    assert inspect_file(files[0]).kind == "lc"
    assert inspect_file(files[1]).kind == "bc"
    lc, bc, reports = classify(files)
    assert len(lc) == 2 and len(bc) == 2


def test_missing_required_column_is_explained(data_dir, tmp_path):
    d, _ = data_dir
    f = _export_month_csvs(d, tmp_path, months=("202405",))[0]
    df = pd.read_csv(f, dtype=str, encoding="utf-8-sig").drop(columns=["cnt"])
    bad = tmp_path / "bad.csv"
    df.to_csv(bad, index=False)
    with pytest.raises(SchemaError, match="cnt"):
        classify([bad])


def test_session_upload_build_and_cleanup(data_dir, tmp_path):
    d, _ = data_dir
    files = _export_month_csvs(d, tmp_path)
    s = new_session(tmp_path / "work")
    for f in files + files[:1]:        # 같은 달을 두 번 올려도 중복 없음
        s.save_upload(f.name, f.read_bytes())
    q = s.build()
    assert q["lc_files"] == 2 and q["lc_months"] == 2
    con = duckdb.connect(str(s.db), read_only=True)
    n = con.execute("SELECT count(*) FROM tb_local_currency").fetchone()[0]
    dup = con.execute("SELECT count(*) - count(DISTINCT (base_ymd, zip_code, card_nm, biz_nm)) FROM tb_local_currency").fetchone()[0]
    filled = con.execute("SELECT count(*) FROM tb_bc_jeju_emd_v02 WHERE pt_year IS NULL").fetchone()[0]
    con.close()
    assert n > 0 and dup == 0 and filled == 0   # 빠진 pt_year는 연월에서 채움
    s.close()
    assert not s.dir.exists()


def test_only_csv_allowed(tmp_path):
    s = new_session(tmp_path / "work")
    with pytest.raises(ValueError):
        s.save_upload("data.xlsx", b"x")
    s.close()


def test_same_name_different_month_kept(tmp_path):
    """센터 기본 파일명으로 여러 달을 받아도 덮어쓰지 않는다. 같은 내용은 한 번만."""
    s = new_session(tmp_path / "work")
    a = s.save_upload("download.csv", "base_ymd,amount\n20250101,1\n".encode())
    b = s.save_upload("download.csv", "base_ymd,amount\n20250201,1\n".encode())
    again = s.save_upload("other.csv", "base_ymd,amount\n20250101,1\n".encode())
    assert a.name == "download.csv" and b.name == "download_2.csv" and again is None
    assert len(s.files()) == 2
    s.close()


def test_cp949_converted(tmp_path):
    s = new_session(tmp_path / "work")
    p = s.save_upload("x.csv", "emd,amount\n노형동,1\n".encode("cp949"))
    assert "노형동" in p.read_text(encoding="utf-8")
    s.close()


def test_unknown_file_not_silently_dropped(tmp_path):
    p = tmp_path / "other.csv"
    p.write_text("foo,bar\n1,2\n", encoding="utf-8")
    with pytest.raises(SchemaError, match="파일이 아닙니다"):
        classify([p])


def test_purge_stale(tmp_path):
    s = new_session(tmp_path / "work")
    assert purge_stale(tmp_path / "work", hours=-1) == []
    assert not s.dir.exists()


def test_new_session_removes_leftover_workspaces(tmp_path):
    from src.session import new_session, sessions_root
    a = new_session(tmp_path)
    (a.dir / "x.txt").write_text("이전 이용자")
    b = new_session(tmp_path)              # 새로고침 = 새 작업 공간
    assert not a.dir.exists() and b.dir.exists()
    assert [p.name for p in sessions_root(tmp_path).iterdir()] == [b.id]


def test_clear_uploads_forgets_removed_files(tmp_path):
    from src.session import new_session
    s = new_session(tmp_path)
    s.save_upload("bad.csv", "a,b\n1,2\n".encode())
    s.clear_uploads()
    assert s.files() == []
    assert s.save_upload("bad.csv", "a,b\n1,2\n".encode()) is not None   # 같은 내용도 다시 받을 수 있음
