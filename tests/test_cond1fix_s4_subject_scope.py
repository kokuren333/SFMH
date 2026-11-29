"""COND1_FIX D-73: claims of a multi-topic source that touch none of the job's subject are dropped.

job_996ac0bc13590ab2 (LEV vs CBZ, focal epilepsy) took 22 claims from PMDA 医薬品・医療機器等
安全性情報 No.236 (src_9f9b8bb1f23bb423); 19 were about other articles of the issue (TAXUS stent,
ticlopidine, amiodarone, cibenzoline, edaravone), one of them (clm_7eb7991fef41c9ba) broke S8.
"""

import unittest

from harness.extract import s4_extract
from harness.extract import subject_scope as SS
from tests.fixtures_extract.helpers import Env, RouterRunner, claim, ent, misread, numeric

# S1 of job_996ac0bc13590ab2 (names; the aliases the CKG had for P before S4 are added as in the job).
S1 = {
    "type": "cq", "subject_entity_id": "ent_6f242157bd559bd3",
    "entities": [
        {"entity_id": "ent_6f242157bd559bd3", "entity_type": "disease", "name_ja": "焦点てんかん", "role": "subject"},
        {"entity_id": "ent_04e46f186de61dbd", "entity_type": "guideline", "name_ja": "てんかん診療ガイドライン2018",
         "role": "mention"},
        {"entity_id": "ent_9fda65c98702af5d", "entity_type": "drug", "name_ja": "カルバマゼピン", "role": "mention"},
        {"entity_id": "ent_9388201d92f7cf38", "entity_type": "drug", "name_ja": "レベチラセタム", "role": "mention"},
    ],
    "pico": {
        "population": {"entity_id": "ent_6f242157bd559bd3", "name_ja": "焦点てんかん",
                       "aliases": [{"text": "部分てんかん"}, {"text": "focal epilepsy"}]},
        "intervention": {"entity_id": "ent_9388201d92f7cf38", "name_ja": "レベチラセタム", "name_en": "Levetiracetam"},
        "comparator": {"entity_id": "ent_9fda65c98702af5d", "name_ja": "カルバマゼピン", "name_en": "Carbamazepine"},
        "outcome": {"entity_id": "ent_e68346a1612cac64", "name_ja": "発作抑制・治療継続性および有害事象"},
    },
}

# The 40 claims S4 wrote in job_996ac0bc13590ab2, grouped by source (text as recorded).
COND1_CLAIMS = [
    ('label', 'src_d6fd7527e801d1e8', [
        ('clm_0309063789bcbdef', '強直間代発作の成人では、カルバマゼピンを通常1日量200～400mgから開始し、通常1日600mgまで徐々に増量し、症状により1日1,200mgまで増量できる；小児では通常1日100～600mgを分割経口投与する。'),
        ('clm_3a216472b2f17cef', 'カルバマゼピンの効能・効果には、てんかんの痙攣発作のうち強直間代発作（全般痙攣発作、大発作）が含まれる。'),
        ('clm_e12794f8ab138e8c', 'カルバマゼピンは神経細胞の電位依存性ナトリウムチャンネルの活動を制限し、過剰な興奮を抑制することで抗てんかん作用を示すと考えられている。'),
        ('clm_e9df2762c9ee288f', 'カルバマゼピンの連用中に投与量を急激に減らすか中止すると、てんかん重積状態があらわれることがある。'),
    ]),
    ('pmda_safety', 'src_9f9b8bb1f23bb423', [
        ('clm_04cca97e256f87fa', '関係企業の推計によるコハク酸シベンゾリン経口剤の年間使用者数は平成18年1月から12月までで約11万人であった。'),
        ('clm_2b5fa5dc74f85a59', '関係企業の推計による塩酸アミオダロン経口剤の年間使用者数は平成18年に約2万8000人であった。'),
        ('clm_2cd7628238ed81cd', 'コハク酸シベンゾリン経口剤使用者における因果関係が否定できない間質性肺炎の副作用報告は直近約3年間で3例であった。'),
        ('clm_382e5ea7710825eb', 'カルバマゼピンはポルフィリン症の患者に禁忌である。'),
        ('clm_50107431e7526145', 'チクロピジン塩酸塩製剤の投与開始後2ヶ月間は、原則として1回2週間分を処方する。'),
        ('clm_5ebe7c8e2c2b5c94', '塩酸アミオダロン経口剤使用者における因果関係が否定できない甲状腺機能亢進症または甲状腺炎の副作用報告は直近約3年間で9例であり、うち1例が死亡した。'),
        ('clm_77e8df580add3a30', 'カルバマゼピン投与患者では、皮膚症状（蝶形紅斑など）、発熱、関節痛、白血球減少、血小板減少、抗核抗体陽性などのSLE様症状があらわれることがある。'),
        ('clm_7eb7991fef41c9ba', 'TAXUSエクスプレス2ステント留置患者には、アスピリンを無期限に投与し、チクロピジン塩酸塩製剤を術後少なくとも6ヶ月間投与することが推奨されている。'),
        ('clm_9200adead49ca4f8', 'アミオダロンは、成分またはヨウ素への過敏症の既往歴がある患者、および本文に列挙された薬剤を投与中の患者には禁忌である。'),
        ('clm_9218bbd76c09b92a', 'チクロピジン塩酸塩製剤の投与開始後2ヶ月間は、原則として2週間に1回、血球算定と肝機能検査を行う。'),
        ('clm_92e05b733409adcc', 'TAXUSエクスプレス2ステント留置後はチクロピジン塩酸塩製剤による出血および重篤な副作用のリスクが高まるとされている。'),
        ('clm_952e4b82b8219fbd', 'TAXUSエクスプレス2ステントは、冠動脈造影法、PTCA、冠動脈用ステント留置術および抗血小板療法に十分な経験があり、所要の講習を受けた医師が使用する。'),
        ('clm_a532ee3a920cf4fd', 'カルバマゼピン投与患者では、皮膚粘膜眼症候群、中毒性表皮壊死症、紅皮症（剥脱性皮膚炎）があらわれることがある。'),
        ('clm_a857b833f3b9a38d', '関係企業の推計によるエダラボンの年間使用者数は、平成18年3月から平成19年2月までで約14万人であった。'),
        ('clm_aaf7ddfa90be87b6', '塩酸アミオダロン経口剤使用者における因果関係が否定できない甲状腺機能低下症の副作用報告は直近約3年間で5例であった。'),
        ('clm_abac97df7a00c969', 'エダラボン使用者における因果関係が否定できない劇症肝炎の副作用報告は直近約3年間で6例であり、うち1例が死亡した。'),
        ('clm_c548ac7224674f07', 'TAXUSエクスプレス2ステントでは、6ヶ月未満の抗血小板療法における安全性は確認されていない。'),
        ('clm_c6a44a566f0dac90', 'チクロピジン塩酸塩製剤では、血栓性血小板減少性紫斑病、無顆粒球症、重篤な肝障害などの重大な副作用が主に投与開始後2ヶ月以内に発現し、死亡例も報告されている。'),
        ('clm_c8effd9f77e683e0', 'TAXUSエクスプレス2ステントに係る標準的な抗血小板療法にはアスピリン製剤とチクロピジン塩酸塩製剤が用いられる。'),
        ('clm_ce26a0d703a238e0', '塩酸アミオダロン経口剤では甲状腺機能亢進症、甲状腺炎または甲状腺機能低下症が現れることがあり、甲状腺機能亢進症と甲状腺炎では致死例も報告されている。'),
        ('clm_d621bd562743b70d', 'エダラボン投与により急性腎不全、腎機能障害の増悪、重篤な肝障害または播種性血管内凝固症候群が現れ、致命的な経過をたどることがある。'),
        ('clm_ffc91cefcadc889e', 'コハク酸シベンゾリン経口剤では、発熱、咳嗽、呼吸困難、胸部X線異常などを伴う間質性肺炎が現れることがあり、その場合は投与を中止して適切な処置を行う。'),
    ]),
    ('sr_ma', 'src_14425bb2aabd103a', [
        ('clm_2435bee4c65d23a6', '焦点発作のある人における理由を問わない治療失敗までの時間のHRは、ラモトリギン対カルバマゼピンで1.26（95% CI 1.10–1.44）だった。'),
        ('clm_43f0acf512771450', '焦点発作のある人では、カルバマゼピン、ラモトリギン、レベチラセタムが、治療失敗と発作抑制の点で最も良好なプロファイルを示す。'),
        ('clm_4820e580ed397dd5', '抗てんかん薬を用いた研究で最も多く報告された有害事象は、眠気・疲労、頭痛・片頭痛、胃腸障害、めまい・失神感、発疹・皮膚障害だった。'),
        ('clm_8e282c52e47f83a9', '焦点発作のある人における理由を問わない治療失敗までの時間のHRは、ラモトリギン対レベチラセタムで1.01（95% CI 0.88–1.20）だった。'),
        ('clm_a38441a44ffb4d05', '焦点発作のある人では、治療失敗のいずれの評価項目でもラモトリギンとレベチラセタムに有意差は示されず、両薬は他の抗てんかん薬より良好に見えた。'),
        ('clm_d067656e2392cd29', '適格参加者のうち少なくとも1つの評価項目について個人参加者データが提供された割合は67%（14,789/22,049人）で、適格89試験中39試験からデータが得られた。'),
    ]),
    ('pmda_safety', 'src_8b83b51b60682fad', [
        ('clm_3cab96d779c423ed', 'レベチラセタムの使用では、ミオグロビン尿を伴う腎機能低下がみられることがある。'),
        ('clm_588db0ea4747e2b9', 'レベチラセタム使用中に発熱、筋強剛、血清CK（CPK）上昇、頻脈、血圧の変動、意識障害、発汗過多、白血球の増加等があらわれた場合は、投与を中止し、体冷却、水分補給、呼吸管理等の適切な処置を行う。'),
        ('clm_f22cc6a8c52c40a3', 'レベチラセタムの使用により、悪性症候群があらわれることがある。'),
    ]),
    ('guideline', 'src_c9e6fe8018141592', [
        ('clm_4353b5a67018d5a6', 'てんかん診療ガイドライン2018によれば、レベチラセタムは強直間代発作に対する併用療法として承認されている。'),
        ('clm_b7e8fb07c6f4b150', 'てんかん診療ガイドライン2018は、カルバマゼピンを承認されている抗てんかん薬として掲載している。'),
        ('clm_c1e5376dcb9d7865', 'てんかん診療ガイドライン2018によれば、レベチラセタムは4歳以上の部分発作に対する単剤療法として承認されている。'),
    ]),
    ('guideline', 'src_0b502dcd0a6b76c1', [
        ('clm_5e791c687d49a0ea', '薬物の適応拡大を受けて、ガイドラインを訂正する追補版を発行した。'),
        ('clm_fd571ca5f3cb995d', 'ガイドラインのCQ3-2は、新規発症の部分てんかんに対する選択薬を問いとして示している。'),
    ]),
]

OFF_TOPIC_EXPECTED = {
    "clm_7eb7991fef41c9ba", "clm_c8effd9f77e683e0", "clm_c548ac7224674f07", "clm_92e05b733409adcc",
    "clm_9218bbd76c09b92a", "clm_c6a44a566f0dac90", "clm_50107431e7526145", "clm_952e4b82b8219fbd",
    "clm_abac97df7a00c969", "clm_a857b833f3b9a38d", "clm_d621bd562743b70d", "clm_5ebe7c8e2c2b5c94",
    "clm_aaf7ddfa90be87b6", "clm_2b5fa5dc74f85a59", "clm_9200adead49ca4f8", "clm_ce26a0d703a238e0",
    "clm_2cd7628238ed81cd", "clm_04cca97e256f87fa", "clm_ffc91cefcadc889e",
}


def extract_of(items):
    return {"sv_id": "sv_x", "claims": [{"id": cid, "chunk": 0, "claim": {"text": t, "claim_type": "harm",
                                                                          "entities": []}, "snippets": []}
                                        for cid, t in items], "discarded": {}, "discards": []}


class TermTests(unittest.TestCase):
    def test_terms_from_pico_and_subject(self):
        terms = SS.build_terms(S1)
        self.assertTrue(terms.matches("カルバマゼピン投与患者では…"))
        self.assertTrue(terms.matches("Levetiracetam was well tolerated"))
        self.assertTrue(terms.matches("新規発症の部分てんかんに対する選択薬"))
        self.assertIsNone(terms.matches("TAXUSエクスプレス2ステント留置患者には、アスピリンを無期限に投与し"))
        # the outcome concept and mention-only entities are not subject terms
        self.assertIsNone(terms.matches("てんかん診療ガイドライン2018は改訂された"))

    def test_ascii_terms_on_word_boundaries(self):
        terms = SS.SubjectTerms(["LEV", "カルバマゼピン"])
        self.assertTrue(terms.matches("LEV群では"))
        self.assertTrue(terms.matches("in the LEV arm"))
        self.assertIsNone(terms.matches("LEVEL of evidence"))

    def test_entity_names_count(self):
        terms = SS.build_terms(S1)
        raw = {"text": "本剤の投与でSJSが現れることがある。",
               "entities": [ent("テグレトール", "subject", "drug", "Carbamazepine")]}
        self.assertTrue(SS.claim_mention(raw, terms))


class Cond1ReplayTests(unittest.TestCase):
    """The rule on the 40 claims of the previous job: what is dropped and what stays."""

    def test_replay_40_claims(self):
        terms = SS.build_terms(S1)
        dropped_all, kept_all, judged = set(), set(), 0
        for stype, _sid, items in COND1_CLAIMS:
            out, dropped, tally = SS.filter_extract(extract_of(items), {"source_type": stype}, terms)
            judged += tally["judged"]
            dropped_all |= {d["claim_id"] for d in dropped}
            kept_all |= {c["id"] for c in out["claims"]}
            if dropped:
                self.assertEqual(out["discarded"]["off_subject"], len(dropped))
                self.assertEqual([d["reason"] for d in out["discards"]], ["off_subject"] * len(dropped))
        self.assertEqual(sum(len(items) for _t, _s, items in COND1_CLAIMS), 40)
        self.assertIn("clm_7eb7991fef41c9ba", dropped_all)
        self.assertEqual(dropped_all, OFF_TOPIC_EXPECTED)
        self.assertEqual(len(kept_all), 21)
        self.assertEqual(judged, 25)            # the two PMDA safety sources (22 + 3); others not judged
        # carbamazepine articles of the same issue stay (SJS/TEN, SLE-like, porphyria)
        for cid in ("clm_382e5ea7710825eb", "clm_a532ee3a920cf4fd", "clm_77e8df580add3a30"):
            self.assertIn(cid, kept_all)
        # levetiracetam revision notice, label, Cochrane SR and guideline (generic epilepsy statements too)
        for cid in ("clm_f22cc6a8c52c40a3", "clm_3cab96d779c423ed", "clm_0309063789bcbdef",
                    "clm_4820e580ed397dd5", "clm_d067656e2392cd29", "clm_5e791c687d49a0ea"):
            self.assertIn(cid, kept_all)

    def test_single_topic_sources_not_judged(self):
        terms = SS.build_terms(S1)
        items = [("clm_0000000000000001", "TAXUSエクスプレス2ステントの記事")]
        for stype in ("label", "rct", "guideline", "sr_ma", "pmda_review"):
            out, dropped, tally = SS.filter_extract(extract_of(items), {"source_type": stype}, terms)
            self.assertEqual(dropped, [])
            self.assertFalse(tally["applied"])

    def test_no_subject_terms_drops_nothing(self):
        items = [("clm_0000000000000001", "TAXUSエクスプレス2ステントの記事")]
        out, dropped, _ = SS.filter_extract(extract_of(items), {"source_type": "pmda_safety"},
                                            SS.build_terms({}))
        self.assertEqual(dropped, [])
        self.assertEqual(len(out["claims"]), 1)

    def test_memo_not_mutated(self):
        ex = extract_of([("clm_0000000000000001", "アミオダロンの記事"), ("clm_0000000000000002", "カルバマゼピンの記事")])
        SS.filter_extract(ex, {"source_type": "pmda_safety"}, SS.build_terms(S1))
        self.assertEqual(len(ex["claims"]), 2)
        self.assertEqual(ex["discarded"], {})


SAFETY_TEXT = ("医薬品・医療機器等安全性情報 No.236\n"
               "1．TAXUSエクスプレス2ステント留置患者には、アスピリンを無期限に投与し、チクロピジン塩酸塩製剤を術後少なくとも6ヶ月間投与する。\n"
               "2．カルバマゼピン投与患者では、皮膚粘膜眼症候群、中毒性表皮壊死症があらわれることがある。\n")
TAXUS_SNIPPET = SAFETY_TEXT.split("\n")[1][2:]
CBZ_SNIPPET = SAFETY_TEXT.split("\n")[2][2:]


def handler(claims):
    def fn(role, prompt, input_text, variables):
        if prompt == "extract_claims":
            return {"claims": claims}
        if prompt == "extract_second":
            return {"found": False, "measure": None, "value": None, "ci_low": None, "ci_high": None,
                    "ci_level": None, "unit": None, "analysis_set": None, "snippet": None}
        raise AssertionError(prompt)
    return fn


class S4StageTests(unittest.TestCase):
    def test_stage_drops_off_subject_claim_and_records_it(self):
        env = Env(self)
        _src, sv = env.add_source(SAFETY_TEXT, name="pmda236", source_type="pmda_safety", jurisdiction="JP",
                                  title="医薬品・医療機器等安全性情報 No.236")
        taxus = claim(TAXUS_SNIPPET, snippets=[TAXUS_SNIPPET], entities=[ent("チクロピジン塩酸塩", "subject", "drug")],
                      num=numeric("投与期間", "術後少なくとも6ヶ月間", None, None, population=None,
                                  quantities=[{"label": "チクロピジン", "value": "少なくとも6", "unit": "ヶ月間",
                                               "stage": None, "analysis_set": None, "reason": None}]),
                      mis=misread(), jurisdiction="JP", decisive=True)
        cbz = claim(CBZ_SNIPPET, "harm", snippets=[CBZ_SNIPPET], entities=[ent("カルバマゼピン", "subject", "drug")],
                    jurisdiction="JP")
        runner = RouterRunner(handler([taxus, cbz]))
        out = s4_extract.run(env.ctx(runner, s1=S1))
        self.assertEqual(runner.count(role="second_extract"), 0)    # no model call for an off-subject number
        self.assertEqual(out["source_versions"][sv["id"]]["chunk_errors"], 0)
        self.assertEqual([c["text"] for c in env.claims()], [CBZ_SNIPPET])
        self.assertEqual(out["discarded_total"], {"off_subject": 1})
        self.assertEqual(out["discards"][0]["reason"], "off_subject")
        self.assertTrue(out["discards"][0]["text"].startswith("TAXUS"))
        self.assertEqual(out["source_versions"][sv["id"]]["discarded"], {"off_subject": 1})
        self.assertEqual(out["subject_scope"]["dropped"], 1)
        self.assertEqual(out["subject_scope"]["source_versions"][sv["id"]]["kept"], 1)

    def test_resume_gives_same_result(self):
        """Phase A is memoised raw; the drop is recomputed the same on a re-run."""
        env = Env(self)
        env.add_source(SAFETY_TEXT, name="pmda236", source_type="pmda_safety", jurisdiction="JP")
        cbz = claim(CBZ_SNIPPET, "harm", snippets=[CBZ_SNIPPET],
                    entities=[ent("カルバマゼピン", "subject", "drug")], jurisdiction="JP")
        other = claim(TAXUS_SNIPPET, "background", snippets=[TAXUS_SNIPPET], entities=[], jurisdiction="JP")
        runner = RouterRunner(handler([cbz, other]))
        first = s4_extract.run(env.ctx(runner, s1=S1))
        second = s4_extract.run(env.ctx(runner, s1=S1))
        self.assertEqual(runner.count(prompt="extract_claims"), 1)
        self.assertEqual(first["discarded_total"], {"off_subject": 1})
        self.assertEqual(first["discarded_total"], second["discarded_total"])
        self.assertEqual(first["subject_scope"], second["subject_scope"])


if __name__ == "__main__":
    unittest.main()
