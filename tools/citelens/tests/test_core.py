from citelens.match import cluster
from citelens.tei import find_locator, parse_tei

TEI = """<?xml version="1.0" encoding="UTF-8"?>
<TEI xmlns="http://www.tei-c.org/ns/1.0">
 <teiHeader><fileDesc><titleStmt><title level="a" type="main">A Test Paper</title></titleStmt></fileDesc></teiHeader>
 <text><body>
  <div><head n="2">Related Work</head>
   <p><s coords="3,1,1,1,1">We use the bound of <ref type="bibr" target="#b0" coords="3,2,2,2,2">[1, Thm 3.1]</ref> and
      follow <ref type="bibr" target="#b1">[2]</ref>.</s>
      <s coords="4,1,1,1,1">Lemma 2 of <ref type="bibr" target="#b1">[2]</ref> gives the rest.</s></p>
  </div>
 </body>
 <back><div><listBibl>
  <biblStruct xml:id="b0"><analytic><title level="a">Attention Is All You Need</title>
    <author><persName><forename>Ashish</forename><surname>Vaswani</surname></persName></author></analytic>
    <monogr><title level="m">NeurIPS</title><imprint><date when="2017"/></imprint></monogr>
    <note type="raw_reference">A. Vaswani et al. Attention is all you need. NeurIPS 2017. arXiv:1706.03762</note></biblStruct>
  <biblStruct xml:id="b1"><analytic><title level="a">Deep residual learning</title></analytic>
    <monogr><imprint><date when="2016"/></imprint></monogr><idno type="DOI">10.1109/CVPR.2016.90</idno></biblStruct>
 </listBibl></div></back></text></TEI>"""


def test_parse_refs_and_cites():
    r = parse_tei(TEI)
    assert r.title == "A Test Paper"
    assert [x.local_id for x in r.refs] == ["b0", "b1"]
    assert r.refs[0].arxiv == "1706.03762" and r.refs[0].year == 2017
    assert r.refs[1].doi == "10.1109/cvpr.2016.90"
    c0 = [c for c in r.cites if c.target == "b0"][0]
    assert c0.marker == "[1, Thm 3.1]"
    assert c0.sentence[c0.mark_start:c0.mark_end] == "[1, Thm 3.1]"
    assert c0.locator == "Thm 3.1" and c0.page == 3 and c0.section == "2 Related Work"
    b1 = [c for c in r.cites if c.target == "b1"]
    assert len(b1) == 2 and b1[1].locator == "Lemma 2" and b1[1].page == 4


def test_locators():
    assert find_locator("(Smith, 2020, p. 45)", "", "") == "p. 45"
    assert find_locator("[3", ", Section 4.2] shows", "") == "Section 4.2"
    assert find_locator("[3]", "", "文献の定理3の") == "定理3"
    assert find_locator("[4]", "", "see Eq. (12) in ") == "Eq. (12)"
    assert find_locator("[7]", " shows that", "as") is None


def test_cluster():
    refs = [
        dict(id=1, paper_id=1, title="Attention Is All You Need", year=2017, doi=None, arxiv=None, raw=None),
        dict(id=2, paper_id=2, title="Attention is all you need.", year=2017, doi=None, arxiv=None, raw=None),
        dict(id=3, paper_id=3, title="Something else entirely here", year=2017, doi=None, arxiv="1706.03762", raw=None),
        dict(id=4, paper_id=3, title="Attention Is All You Need", year=2010, doi=None, arxiv=None, raw=None),
        dict(id=5, paper_id=1, title="x", year=None, doi=None, arxiv="1706.03762", raw=None),
    ]
    cl = cluster(refs)
    assert cl[1] == cl[2]          # fuzzy title
    assert cl[3] == cl[5]          # arXiv id
    assert cl[4] != cl[1]          # year too far apart
    cl = cluster(refs, splits=[2])
    assert cl[2] != cl[1]
    cl = cluster(refs, merges=[(1, 3)])
    assert cl[1] == cl[3] == cl[5]


def test_cluster_grobid_quirks():
    refs = [
        dict(id=1, paper_id=1, title="Skip-thought vectors", year=2015, doi=None, arxiv=None, raw=None),
        dict(id=2, paper_id=2, title="Raquel Urtasun, and Sanja Fidler. Skip-thought vectors", year=2015,
             doi=None, arxiv=None, raw=None),
        dict(id=3, paper_id=1, title="Distributed representations of words and phrases and their compositionality",
             year=2013, doi=None, arxiv=None, raw=None),
        dict(id=4, paper_id=2, title="Distributed representations of words and phrases and their compositionality",
             year=2009, doi=None, arxiv=None, raw=None),
        dict(id=5, paper_id=3, title="The third PASCAL recognizing textual entailment challenge", year=2007,
             doi=None, arxiv=None, raw=None),
        dict(id=6, paper_id=2, title="The fifth PASCAL recognizing textual entailment challenge", year=2009,
             doi=None, arxiv=None, raw=None),
    ]
    cl = cluster(refs)
    assert cl[1] == cl[2]
    assert cl[3] == cl[4]
    assert cl[5] != cl[6]


def test_label_resolution():
    from citelens.labels import _bracket, _resolve
    lower = {k.lower().replace(" ", ""): "L:" + k for k in ["H 1", "H 4", "H 7", "H 8", "H 10", "Gaw", "C-Chu 1"]}
    assert _resolve("[H 7,8]", lower) == (["L:H 7", "L:H 8"], [])
    assert _resolve("[H 1,10]", lower) == (["L:H 1", "L:H 10"], [])
    assert _resolve("[H 4, §16 -22, 25, 26]", lower) == (["L:H 4"], ["§16 -22", "25", "26"])
    assert _resolve("[Gaw,§3]", lower) == (["L:Gaw"], ["§3"])
    assert _resolve("[C-Chu 1]", lower) == (["L:C-Chu 1"], [])
    s = "see [Gaw,§3] and refs"
    assert _bracket(s, s.index("§"), s.index("]") + 1) == (4, 12)


def test_plaintext_markers():
    from citelens.plaintext import MARK, _expand, _sentences
    s = "中尾 [2] による研究を源流として，Plum [3, 定理 2.1]，大石 [1, 4-6] らによって発展してきた．次の文．"
    ms = list(MARK.finditer(s))
    assert [m.group(1) for m in ms] == ["2", "3", "1, 4-6"]
    assert ms[1].group(2) == "定理 2.1"
    assert _expand("1, 4-6") == [1, 4, 5, 6]
    assert len(_sentences(s)) == 2
    assert len(_sentences("By Thm 3.1 we get x. Then y.")) == 2


def test_japanese_entry():
    from citelens.plaintext import _fix_japanese
    from citelens.tei import Ref
    r = Ref(local_id="x", title="電気学会論文誌. A")
    _fix_japanese(r, "上田皖亮. 非線形性に基づく確率統計現象. 電気学会論文誌. A, Vol. 98, No. 3, pp. 167–173, 1978.")
    assert r.title == "非線形性に基づく確率統計現象" and r.authors == "上田皖亮" and r.year == 1978
    r = Ref(local_id="y")
    _fix_japanese(r, "高島陸斗．無限次元ガウスの消去法を用いた精度保証法．千葉工業大学，修士論文，2025．")
    assert r.title == "無限次元ガウスの消去法を用いた精度保証法" and r.year == 2025


def test_cluster_japanese():
    from citelens.match import norm_title
    assert norm_title("遅延 van der Pol-Duﬃng 方程式の精度保証付き数値計算") == "遅延 van der pol duffing 方程式の精度保証付き数値計算"
    assert norm_title("精度保証付き 数値計算の基礎") == "精度保証付き数値計算の基礎"
    assert norm_title("Résumé") == "resume" and norm_title("がく") == "がく"
    refs = [
        dict(id=1, paper_id=1, title="精度保証付き数値計算の基礎", year=2018, doi=None, arxiv=None, raw=None),
        dict(id=2, paper_id=2, title="精度保証付き 数値計算の基礎", year=2018, doi=None, arxiv=None, raw=None),
        dict(id=3, paper_id=3, title="遅延 van der pol-duffing 方程式の精度保証付き数値計算", year=2022,
             doi=None, arxiv=None, raw=None),
        dict(id=4, paper_id=1, title="Van der Pol Duffing", year=2022, doi=None, arxiv=None, raw=None),
    ]
    cl = cluster(refs)
    assert cl[1] == cl[2]
    assert cl[3] != cl[4]
