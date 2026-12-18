"""Rule tests derived directly from the spec sections 3-12.  Run: python -m unittest discover -s tests -v"""
import html
import os
import sys
import tempfile
import unittest
from datetime import datetime, date

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from agent import config as C, data_roles, dates, excel, pipeline, rules  # noqa: E402
from agent import company_type as CT  # noqa: E402
from agent.location import classify  # noqa: E402
from agent.models import RawJob, Job, SourceStatus  # noqa: E402

NOW = datetime(2026, 9, 24, 8, 0, tzinfo=dates.TZ)
DA_DESC = ("We are looking for a Data Analyst to analyze data, build dashboards and reports, define KPIs and "
           "provide insights to stakeholders. Requirements: 2+ years of experience with SQL and Tableau. "
           "You will work closely with Data Engineers and Product.")
NO_KW_DESC = ("We are looking for an analyst to analyze business performance, build reports and dashboards, "
              "define KPIs and provide insights and recommendations to management using Excel.")
DE_DESC = ("Build and maintain scalable data pipelines with Airflow, Spark and Kafka. Develop ETL processes, "
           "data infrastructure and data lake on AWS, CI/CD, Docker, Kubernetes. Strong Python and SQL, Scala.")


def raw(title="Data Analyst", desc=DA_DESC, loc="Tel Aviv, Israel", posted="2026-09-20", updated="", ctx=False,
        url="https://example.com/job/1"):
    return RawJob(title=title, company="Acme", source="Test", url=url, description=desc, location=loc,
                  posted_raw=posted, updated_raw=updated, israeli_context=ctx)


class Stage1Titles(unittest.TestCase):
    def test_listed_and_variants(self):
        for t in ["Data Analyst", "DATA ANALYST", "Data-Analyst", "Senior Data & Analytics Analyst",
                  "Data Analyst / BI Analyst", "Data Analyst/ית", "Data Analyst - אנליסט/ית נתונים",
                  "BI Analyst/ית", "Sr. Product Analyst", "אנליסטית נתונים", "דאטה אנליסטית", "אנליסט/ית BI",
                  "אנליסטית פיננסית", "UA Analyst", "Credit Risk Analyst", "BI & Data Analyst"]:
            self.assertIn(rules.title_class(t), ("listed", "variant"), t)

    def test_excluded_titles(self):
        for t in ["Data Engineer", "Senior Data Scientist", "BI Developer", "Analytics Engineer", "DBA",
                  "ETL Developer", "Machine Learning Engineer", "Data Architect", "Full Stack Engineer"]:
            self.assertEqual(rules.title_class(t), "excluded", t)
            self.assertFalse(rules.is_potential(t), t)

    def test_non_data_analyst_titles_found_in_live_runs(self):
        for t in ["SOC Analyst", "Malware Analyst", "Security Analyst", "System Analyst", "מנתח/ת מערכות",
                  "Data Science & AI Lead", "Data Analytics Architect"]:
            self.assertFalse(rules.is_potential(t), t)
        for t in ["Senior Cyber Data Analyst", "Security Data Analyst"]:
            self.assertTrue(rules.is_potential(t), t)

    def test_precision_cases_from_full_run(self):
        for t in ["Data Engineering Team Lead", "BI & Data Engineering Team Leader", "Data & AI Product Manager",
                  "Director of Data", "Senior Marketing Data & Growth Manager", "AI Data Lead",
                  "Security Researcher Team Lead", "Senior Cyber Security Researcher", "אנליסט /ית NOC",
                  "ראש/ת צוות BI", "Senior Analytics Engineer – AI Analytics Platform"]:
            self.assertFalse(rules.is_potential(t), t)
        for t in ["מנתח-ת נתונים סניור", "מנתחת נתונים", "Senior Marketing Analytics", "מיישם BI", "Senior Economist"]:
            self.assertTrue(rules.is_potential(t), t)

    def test_precision_cases_round2(self):
        for t in ["Failure Analysis and Quality Control Team Leader", "Systems Analysis Team Lead",
                  "Head of Systems Analysis Team", "Senior Static Timing Analysis (STA) Engineer (IL)",
                  "Security Operations Center Analyst", "אנליסט.ית NOC",
                  "Analytics Predictive Analytics Solution Engineer"]:
            self.assertFalse(rules.is_potential(t), t)
        for t in ["אנליסט.ית שיווק", "אנליסט /ית תפעולית", "דרוש.ה אנליסט.ית נתונים"]:
            self.assertTrue(rules.is_potential(t), t)

    def test_title_abroad(self):
        job, why, _ = pipeline.evaluate(raw(title="Analyst, Marketing Analytics (Bangkok Based, relocation provided)",
                                            loc="Tel Aviv-Yafo, Israel"), NOW)
        self.assertIsNone(job)
        job, _, _ = pipeline.evaluate(raw(title="Data Analyst (Tel Aviv)"), NOW)
        self.assertIsNotNone(job)

    def test_combined_titles(self):
        for t in ["BI Developer / Data Analyst", "Data Engineer & Analyst"]:
            self.assertEqual(rules.title_class(t), "combined", t)

    def test_candidate_nonstandard(self):
        self.assertEqual(rules.title_class("Reporting & Insights Specialist"), "candidate")
        self.assertIsNone(rules.title_class("Account Executive"))
        self.assertFalse(rules.is_potential("Backend Developer"))


class Stage3Keywords(unittest.TestCase):
    def test_case_insensitive(self):
        for d in ["experience with sql", "Sql is a must", "SQL", "BigQuery", "power bi", "PowerBI", "Pandas",
                  "data warehouse", "DWH", "databases", "Qlik Sense", "Snowflake", "PostgreSQL", "T-SQL"]:
            self.assertTrue(rules.find_keywords(d), d)

    def test_no_false_hits(self):
        for d in ["NoSQL only", "snowflakes falling", "pythonic", "we love data", "Excel wizard"]:
            self.assertFalse(rules.find_keywords(d), d)

    def test_hebrew_equivalents(self):
        self.assertTrue(rules.find_keywords("ניסיון בעבודה עם מסדי נתונים"))
        self.assertFalse(rules.find_keywords("ניסיון בעבודה בנתונים ובאקסל"))

    def test_title_without_keyword_is_rejected(self):
        job, why, _ = pipeline.evaluate(raw(title="Senior Data Analyst", desc=NO_KW_DESC), NOW)
        self.assertIsNone(job)
        self.assertEqual(why, "אין מילת מפתח בתיאור")


class Stage4Essence(unittest.TestCase):
    def test_da_mentions_engineers_ok(self):
        job, why, _ = pipeline.evaluate(raw(), NOW)
        self.assertIsNotNone(job, why)

    def test_engineering_role_with_analyst_word_rejected(self):
        ok, _ = rules.essence("BI Developer / Data Analyst", DE_DESC)
        self.assertFalse(ok)

    def test_combined_title_analytics_ok(self):
        ok, _ = rules.essence("BI Developer / Data Analyst", DA_DESC + " Ad-hoc analysis, trends, A/B tests.")
        self.assertTrue(ok)

    def test_data_engineer_excluded_even_with_keywords(self):
        job, why, _ = pipeline.evaluate(raw(title="Data Engineer", desc=DE_DESC), NOW)
        self.assertIsNone(job)


class Stage5Location(unittest.TestCase):
    def check(self, loc, expected, **kw):
        self.assertEqual(classify(loc, **kw)[0], expected, loc)

    def test_israel(self):
        for loc in ["Tel Aviv-Yafo", "Tel Aviv District, Israel", "Herzliya", "רמת גן", "Petah Tikva, Israel",
                    "Israel", "Remote, Israel", "צפון תל אביב", "Ness Ziona", "Glilot", "רמת גן / גבעתיים"]:
            self.check(loc, "israel")

    def test_excluded(self):
        for loc in ["Rehovot", "רחובות", "Rishon LeZion", "ראשון לציון", "Jerusalem, Israel", "ירושלים",
                    "Haifa", "Yokneam Illit, Northern District, Israel", "Beer Sheva", "באר שבע", "Ashdod",
                    "צפון", "דרום", "Northern District, Israel", "Southern District"]:
            self.check(loc, "excluded")

    def test_country_code_abroad_beats_israel_mention(self):
        desc = "We have offices in Tel Aviv and the US"
        for loc in ["Teaneck, US", "Detroit, US", "London, GB"]:
            self.check(loc, "foreign", description=desc)
        self.check("Tel Aviv, IL", "israel")

    def test_kiryat_spelled_with_one_yod(self):
        for loc in ["קרית אתא", "קרית ביאליק", "קרית גת", "קרית שמונה"]:
            self.check(loc, "excluded")
        self.check("קרית אונו", "israel")

    def test_multi_location_with_allowed_city_kept(self):
        self.check("Tel Aviv | Jerusalem", "israel")

    def test_foreign(self):
        for loc in ["New York, NY", "London, UK", "Remote - US", "Berlin, Germany", "Austin, TX"]:
            self.check(loc, "foreign")

    def test_unknown_and_context(self):
        self.assertEqual(classify("", "")[0], "unknown")
        self.assertEqual(classify("", "")[1], C.UNKNOWN)
        self.check("", "israel", israeli_context=True)
        self.check("Remote", "israel", description="Join our team in Tel Aviv")
        self.check("", "israel", url="https://www.company.co.il/careers/123")


class Stage6Dates(unittest.TestCase):
    def test_parse(self):
        cases = {"2026-09-20": date(2026, 9, 20), "2026-09-20T23:30:00Z": date(2026, 9, 21),
                 "20/09/2026": date(2026, 9, 20), "Today": date(2026, 9, 24), "Yesterday": date(2026, 9, 23),
                 "3 days ago": date(2026, 9, 21), "2 weeks ago": date(2026, 9, 10),
                 "Posted 10 days ago": date(2026, 9, 14), "לפני 7 שעות": date(2026, 9, 24),
                 "פורסם לפני 10 ימים": date(2026, 9, 14), "לפני שבועיים": date(2026, 9, 10),
                 "אתמול": date(2026, 9, 23), "1 ימים": date(2026, 9, 23), "30+ days ago": date(2026, 8, 25),
                 1790000000000: date(2026, 9, 21)}
        for raw_, exp in cases.items():
            self.assertEqual(dates.parse_date(raw_, NOW), exp, raw_)

    def test_update_date_wins(self):
        self.assertEqual(dates.relevant_date("2026-08-01", "2026-09-22", NOW), date(2026, 9, 22))

    def test_old_rejected_unknown_kept(self):
        job, why, _ = pipeline.evaluate(raw(posted="2026-08-01"), NOW)
        self.assertIsNone(job)
        job, why, _ = pipeline.evaluate(raw(posted="2026-08-01", updated="2026-09-20"), NOW)
        self.assertIsNotNone(job)
        job, why, _ = pipeline.evaluate(raw(posted=""), NOW)
        self.assertIsNotNone(job)
        self.assertEqual(job.date_display, C.UNKNOWN_DATE)
        self.assertIsNone(job.date_iso)
        job, _, _ = pipeline.evaluate(raw(posted="2026-09-04"), NOW)  # exactly 20 days -> kept
        self.assertIsNotNone(job)


class Cumulative(unittest.TestCase):
    def mk(self, url, d):
        j, _, _ = pipeline.evaluate(raw(url=url, posted=d or "", title="Data Analyst " + url[-1]), NOW)
        return j

    def test_new_dedupe_and_20_day_pruning(self):
        state = {"jobs": [], "last_sent_date": None}
        a = self.mk("https://x.com/job/a", "2026-09-20")
        b = self.mk("https://x.com/job/b", None)
        new, cum, removed = pipeline.update_cumulative(state, [a, b], [], NOW)
        self.assertEqual(len(new), 2)
        state["jobs"] = [j.to_dict() for j in cum]
        # next run: same job again (with tracking params) -> not new
        a2 = self.mk("https://x.com/job/a?utm_source=li", "2026-09-20")
        new, cum, _ = pipeline.update_cumulative(state, [a2], [], NOW)
        self.assertEqual(len(new), 0)
        self.assertEqual(len(cum), 2)
        # 30 days later: dated job removed, undated job kept for verification
        later = datetime(2026, 10, 24, 8, 0, tzinfo=dates.TZ)
        new, cum, removed = pipeline.update_cumulative(state, [], [], later)
        self.assertEqual(removed, 1)
        self.assertEqual([j.date_iso for j in cum], [None])
        # a later run finds a reliable old date for the undated job -> removed
        new, cum, removed = pipeline.update_cumulative({"jobs": [j.to_dict() for j in cum]}, [],
                                                       [(b.key, None, date(2026, 8, 1))], NOW)
        self.assertEqual(removed, 1)


class ExcelFile(unittest.TestCase):
    def test_four_sheets(self):
        j, _, _ = pipeline.evaluate(raw(), NOW)
        dj, _, _ = pipeline.evaluate_data(raw("BI Developer", DATA_DESC), NOW)
        pipeline.finish_data_score(dj)
        with tempfile.TemporaryDirectory() as d:
            p = excel.build(os.path.join(d, "r.xlsx"), [j], [j], [dj], [dj])
            self.assertTrue(excel.verify(p, 1, 1))
            from openpyxl import load_workbook
            wb = load_workbook(p)
            self.assertEqual(wb.sheetnames, ["חדשות אנליסט", "מצטבר אנליסט", "חדשות דאטה", "מצטבר דאטה"])
            self.assertEqual([c.value for c in wb["חדשות אנליסט"][1]], excel.JOB_HEADERS)
            ws = wb["חדשות דאטה"]
            self.assertEqual([c.value for c in ws[1]], excel.DATA_HEADERS)
            self.assertEqual((ws["A2"].value, ws["B2"].value, ws["C2"].value), ("BI Developer", dj.score, dj.category))
            self.assertEqual(ws.freeze_panes, "D2")
            self.assertEqual(ws.cell(row=2, column=12).hyperlink.target, dj.url)
            # empty "new jobs" still produces a valid file with headers only
            p2 = excel.build(os.path.join(d, "r2.xlsx"), [], [j])
            self.assertTrue(excel.verify(p2, 0))


DATA_DESC = ("We are looking for a BI Developer to build Power BI dashboards and SQL stored procedures over our DWH. "
             "Requirements:\n2+ years of experience in the data field\nStrong SQL, Power BI, DAX\n"
             "Advantages:\nPython, dbt, Airflow")


class DataRoles(unittest.TestCase):
    TODAY = date(2026, 12, 5)

    def test_family_by_title(self):
        cases = {"Power BI Developer": "bi", "מפתח/ת DATA להחלפה לחל\"ד": "sql", "BI Data Engineer": "analytics_eng",
                 "Junior Data Engineer": "data_eng", "מהנדסת נתונים": "data_eng", "מיישם/ת BI": "bi",
                 "Technical Project Manager": "project_mgmt", "Data Center Technician": None, "Data Analyst": None}
        for t, fam in cases.items():
            self.assertEqual(data_roles.family_of(t), fam, t)

    def test_sources_open_data_titles_but_analyst_rules_do_not_change(self):
        self.assertTrue(rules.is_wanted("BI Developer"))
        self.assertFalse(rules.is_potential("BI Developer"))
        self.assertTrue(rules.is_wanted("Data Analyst"))
        self.assertFalse(rules.is_wanted("Backend Developer"))

    def test_ceiling_grows_with_time(self):
        self.assertAlmostEqual(data_roles.ceiling("bi", self.TODAY), 4.0)
        self.assertAlmostEqual(data_roles.ceiling("data_eng", self.TODAY), 2.2)
        self.assertAlmostEqual(data_roles.ceiling("product", self.TODAY), 1.6)
        self.assertGreater(data_roles.ceiling("bi", date(2028, 12, 5)), 5.9)

    def test_min_years(self):
        self.assertEqual(data_roles.min_years("Requirements: 3+ years of experience with SQL. 2-4 years in BI"), 2)
        self.assertEqual(data_roles.min_years("ניסיון של שנתיים לפחות בעבודה עם SQL"), 2)
        self.assertEqual(data_roles.min_years("3 שנות ניסיון בפיתוח BI"), 3)
        self.assertIsNone(data_roles.min_years("The company was founded 10 years ago. SQL."))

    def test_accepts_and_scores(self):
        m, why = data_roles.match("BI Developer", DATA_DESC, self.TODAY)
        self.assertIsNotNone(m, why)
        self.assertEqual(m.blockers, [])          # Airflow is listed as an advantage
        self.assertEqual(m.gaps, [])              # dbt / Python are advantages too
        self.assertEqual(m.score, 80 + 15)
        self.assertEqual(data_roles.category(m.score), "להגיש")

    def test_required_blocker_lowers_score(self):
        desc = ("Data Engineer. Requirements:\n2 years of experience in data\nSQL and ETL\n"
                "Hands-on Spark and Kafka\nExperience with Java")
        m, _ = data_roles.match("Data Engineer", desc, self.TODAY)
        self.assertEqual(sorted(m.blockers), ["Java", "Kafka", "Spark"])
        self.assertIn("ETL", m.gaps)
        self.assertEqual(data_roles.category(m.score), "לדלג")
        self.assertIn("חוסם: ", m.missing())

    def test_rejections(self):
        cases = [
            ("Senior BI Developer", DATA_DESC, "דאטה: כותרת בכירה"),
            ("Data Engineer", DATA_DESC.replace("2+ years", "4+ years"), "דאטה: שנות ניסיון מעל התקרה"),
            ("Integration Engineer", "Integrate RF hardware modules and test them in the lab with oscilloscopes "
                                     "and signal generators. 2 years of experience.", "דאטה: אין כלי דאטה בתיאור"),
            ("Solutions Engineer", DATA_DESC.replace("2+ years of experience", "Experience"), "דאטה: משפחה לג'וניור בלבד"),
        ]
        for title, desc, reason in cases:
            m, why = data_roles.match(title, desc, self.TODAY)
            self.assertIsNone(m, title)
            self.assertEqual(why, reason, title)
        m, why = data_roles.match("Junior Solutions Engineer", DATA_DESC.replace("2+ years", "1 year"), self.TODAY)
        self.assertIsNotNone(m, why)
        # junior-only families accept up to the junior limit (2 years) even though the weighted ceiling is lower
        m, why = data_roles.match("Junior Solutions Engineer", DATA_DESC, self.TODAY)
        self.assertIsNotNone(m, why)
        m, why = data_roles.match("Junior Solutions Engineer", DATA_DESC.replace("2+ years", "3+ years"), self.TODAY)
        self.assertEqual(why, "דאטה: שנות ניסיון מעל התקרה")

    def test_pipeline_location_finance_bonus_and_cumulative(self):
        dj, why, _ = pipeline.evaluate_data(raw("Data Engineer", DATA_DESC, loc="Rehovot, Israel"), NOW)
        self.assertIsNone(dj)
        self.assertTrue(why.startswith("דאטה: מיקום"))
        dj, _, _ = pipeline.evaluate_data(raw("BI Developer", DATA_DESC), NOW)
        base = dj.score
        dj.company_type = CT.BANKS
        pipeline.finish_data_score(dj)
        self.assertEqual(dj.score, base + 10)
        self.assertEqual(dj.family, "פיתוח BI")
        state = {"jobs": [], "data_jobs": []}
        new, cum, _ = pipeline.update_cumulative(state, [dj], [], NOW, key="data_jobs")
        self.assertEqual(len(new), 1)
        state["data_jobs"] = [j.to_dict() for j in cum]
        self.assertEqual(Job.from_dict(state["data_jobs"][0]).score, dj.score)
        new2, _, _ = pipeline.update_cumulative(state, [dj], [], NOW, key="data_jobs")
        self.assertEqual(new2, [])                  # already listed
        _, analyst_cum, _ = pipeline.update_cumulative(state, [], [], NOW)
        self.assertEqual(analyst_cum, [])           # the two lists are separate


class UserLinks(unittest.TestCase):
    def test_parse_and_dedupe(self):
        with tempfile.TemporaryDirectory() as d:
            old = C.USER_SOURCES_DIR
            C.USER_SOURCES_DIR = d
            try:
                with open(os.path.join(d, "a.txt"), "w", encoding="utf-8") as f:
                    f.write("\n  https://a.com/careers  \n# comment\nhttps://a.com/careers\n\nb.co.il/jobs\n"
                            "https://jobs.lever.co/x?utm_source=1\nhttps://jobs.lever.co/x\n")
                links = pipeline.read_user_links()
            finally:
                C.USER_SOURCES_DIR = old
        self.assertEqual(links, ["https://a.com/careers", "https://b.co.il/jobs", "https://jobs.lever.co/x?utm_source=1"])

    def test_same_site_different_path_scanned_once(self):
        with tempfile.TemporaryDirectory() as d:
            old = C.USER_SOURCES_DIR
            C.USER_SOURCES_DIR = d
            try:
                with open(os.path.join(d, "a.txt"), "w", encoding="utf-8") as f:
                    f.write("https://www.max.co.il/jobs/lobby\n")
                with open(os.path.join(d, "b.txt"), "w", encoding="utf-8") as f:
                    f.write("1. https://max.co.il/careers\n"
                            "https://www.comeet.com/jobs/a/11.111\nhttps://www.comeet.com/jobs/b/22.222\n")
                links = pipeline.read_user_links()
            finally:
                C.USER_SOURCES_DIR = old
        self.assertEqual(links, ["https://www.max.co.il/jobs/lobby", "https://www.comeet.com/jobs/a/11.111",
                                 "https://www.comeet.com/jobs/b/22.222"])

    def test_email_body_has_summary_but_no_job_list(self):
        from agent import mailer
        j, _, _ = pipeline.evaluate(raw(title="Unique Data Analyst Title"), NOW)
        body = mailer.body_html("25/09/2026", [j], [j], [SourceStatus("https://a.com", "A", "m")], 0)
        self.assertIn("משרות חדשות:</b> 1", body)
        self.assertIn("קישורים שנסרקו:</b> 1", body)
        self.assertNotIn("Unique Data Analyst Title", body)
        self.assertNotIn("<table", body)


class Timing(unittest.TestCase):
    def test_send_time_is_10_israel_in_summer_and_winter(self):
        from agent.main import at_il
        summer = at_il(date(2026, 7, 1), C.SEND_HOUR)
        winter = at_il(date(2026, 12, 1), C.SEND_HOUR)
        self.assertEqual(summer.utcoffset().total_seconds(), 3 * 3600)
        self.assertEqual(winter.utcoffset().total_seconds(), 2 * 3600)
        self.assertEqual((summer.hour, winter.hour), (10, 10))


class LabeledFieldsOnGenericPages(unittest.TestCase):
    """Generic career pages: a missing location / date is filled from labeled fields on the page."""
    BODY = "<p>" + DA_DESC + "</p>"

    def job(self, html, url="https://careers.example.com/job/1"):
        from agent.sources import generic
        return generic._job_from_page(url, "<html><body><h1>Data Analyst</h1>" + html + "</body></html>")

    def test_value_on_next_line_like_hexion(self):
        j = self.job("<div>Date:&nbsp;Sep 24, 2026</div><div>Location:&nbsp;</div><div>Columbus, OH, US</div>" + self.BODY)
        self.assertEqual(j["location"], "Columbus, OH, US")
        self.assertEqual(j["posted"], "Sep 24, 2026")
        r = raw(desc=j["description"], loc=j["location"], posted=j["posted"], url="https://careers.example.com/job/1")
        self.assertIsNone(pipeline.evaluate(r, NOW)[0])  # abroad -> not in the report

    def test_hebrew_label_same_line_kept(self):
        j = self.job("<div>מיקום: תל אביב</div><div>פורסם: 20/09/2026</div>" + self.BODY)
        self.assertEqual((j["location"], j["posted"]), ("תל אביב", "20/09/2026"))
        r = raw(desc=j["description"], loc=j["location"], posted=j["posted"])
        self.assertIsNotNone(pipeline.evaluate(r, NOW)[0])

    def test_job_type_after_separator_is_dropped(self):
        j = self.job("<div>מיקום:</div><div>חיפה | משרה מלאה</div>" + self.BODY)
        self.assertEqual(j["location"], "חיפה")
        r = raw(desc=j["description"], loc=j["location"])
        self.assertIsNone(pipeline.evaluate(r, NOW)[0])  # Haifa counts as the North -> excluded

    def test_no_labels_behaves_like_before(self):
        j = self.job(self.BODY)
        self.assertEqual(j["location"], "")
        r = raw(desc=j["description"], loc=j["location"], posted="", url="https://careers.example.com/job/1")
        job = pipeline.evaluate(r, NOW)[0]
        self.assertEqual(job.location, C.UNKNOWN)

    def test_structured_location_is_not_overridden(self):
        ld = ('<script type="application/ld+json">{"@type":"JobPosting","title":"Data Analyst","description":"'
              + DA_DESC + '","jobLocation":{"address":{"addressLocality":"Tel Aviv","addressCountry":"IL"}}}</script>')
        j = self.job(ld + "<div>Location: London, UK</div>")
        self.assertIn("Tel Aviv", j["location"])


class CompanyTypeColumn(unittest.TestCase):
    """The agreed "סוג חברה" column: classification, row order, position and frozen columns."""

    def test_classify_by_name(self):
        from agent import company_type as CT
        cases = {"Similarweb": CT.HITECH, "Palo Alto Networks": CT.HITECH, "בנק לאומי": CT.BANKS,
                 "Bank Hapoalim בנק הפועלים": CT.BANKS, "הראל ביטוח ופיננסים": CT.FINANCE,
                 "Cal (Israel Credit Cards)": CT.FINANCE, "EY": CT.CONSULTING, "G-STAT": CT.CONSULTING,
                 "Novo Nordisk": CT.HEALTH, "קופת חולים לאומית": CT.HEALTH, "Keshet Media Group": CT.MEDIA,
                 "פלאפון": CT.MEDIA, "אסם": CT.RETAIL, "Kimberly-Clark": CT.RETAIL, "Thales": CT.INDUSTRY,
                 "Enlight Renewable Energy Ltd (ENLT)": CT.INDUSTRY, "קבוצת ארקיע": CT.OTHER,
                 "החברה המאוחדת לתיירות בעמ": CT.OTHER}
        for company, expected in cases.items():
            self.assertEqual(CT.classify(company)[0], expected, company)

    def test_hidden_and_agencies(self):
        from agent import company_type as CT
        for company in ["חסוי", "- חסוי -", "Confidential- Discreet", "לא צוין במקור",
                        "חברה בתחום הייטק / חומרה / תוכנה / סייבר", "Experis Academy", "לין ביכלר",
                        "יערה פיינר אבחון והשמה בע\"מ", "Recruitx", ""]:
            self.assertEqual(CT.classify(company)[0], CT.AGENCY, company)

    def test_other_signals_when_name_is_unknown(self):
        from agent import company_type as CT
        self.assertEqual(CT.classify("Zorblax", industry="Software Development")[0], CT.HITECH)
        self.assertEqual(CT.classify("Zorblax", industry="Banking")[0], CT.BANKS)
        self.assertEqual(CT.classify("Zorblax", industry="Staffing and Recruiting")[0], CT.AGENCY)
        self.assertEqual(CT.classify("Zorblax", industry="Hospitals and Health Care")[0], CT.HEALTH)
        self.assertEqual(CT.classify("Zorblax", industry="Hospitality")[0], CT.OTHER)
        self.assertEqual(CT.classify("Zorblax", listing_url="https://job-boards.greenhouse.io/zorblax")[0], CT.HITECH)
        self.assertEqual(CT.classify("Zorblax", description="A fast growing startup building a SaaS product")[0],
                         CT.HITECH)
        self.assertEqual(CT.classify("Zorblax", description="We sell furniture")[0], CT.OTHER)

    def test_one_type_per_company(self):
        from agent import company_type as CT
        a = raw(title="Data Analyst", url="https://x.com/1")
        b = raw(title="BI Analyst", url="https://x.com/2")
        a.company = b.company = "Zorblax"
        a.industry = "Banking"
        ja, _, _ = pipeline.evaluate(a, NOW)
        jb, _, _ = pipeline.evaluate(b, NOW)
        types = CT.company_map([(ja, a), (jb, b)], pipeline._company_key)
        self.assertEqual(types, {pipeline._company_key("Zorblax"): CT.BANKS})

    def test_rows_sorted_by_agreed_order_newest_first_inside(self):
        from agent import company_type as CT

        def job(company, ctype, d):
            j, _, _ = pipeline.evaluate(raw(title="Data Analyst " + company, posted=d,
                                            url=f"https://x.com/{company}"), NOW)
            j.company = company
            j.company_type = ctype
            return j
        jobs = [job("r", CT.RETAIL, "2026-09-23"), job("a", CT.AGENCY, "2026-09-23"), job("h1", CT.HITECH, "2026-09-10"),
                job("b", CT.BANKS, "2026-09-22"), job("h2", CT.HITECH, "2026-09-22"), job("o", CT.OTHER, "2026-09-23")]
        jobs.sort(key=lambda j: j.date_iso, reverse=True)
        out = CT.sort_jobs(jobs)
        self.assertEqual([j.company for j in out], ["h2", "h1", "b", "r", "o", "a"])

    def test_cumulative_gets_types_and_order(self):
        from agent import company_type as CT
        state = {"jobs": []}
        bank = raw(title="Data Analyst", url="https://x.com/bank")
        bank.company = "בנק לאומי"
        tech = raw(title="Data Analyst", url="https://x.com/tech", posted="2026-09-10")
        tech.company = "Similarweb"
        jobs = [pipeline.evaluate(r, NOW)[0] for r in (bank, tech)]
        types = CT.company_map(list(zip(jobs, (bank, tech))), pipeline._company_key)
        for j in jobs:
            j.company_type = types[pipeline._company_key(j.company)]
        new, cum, _ = pipeline.update_cumulative(state, jobs, [], NOW, types)
        self.assertEqual([j.company_type for j in new], [CT.HITECH, CT.BANKS])  # tech first despite older date
        # an old saved job without a type (saved before this column existed) is classified by name
        old = {k: v for k, v in cum[1].to_dict().items() if k != "company_type"}
        _, cum2, _ = pipeline.update_cumulative({"jobs": [old]}, [], [], NOW)
        self.assertEqual(cum2[0].company_type, CT.BANKS)

    def test_excel_column_after_role_and_frozen_panes(self):
        from agent import company_type as CT
        from openpyxl import load_workbook
        j, _, _ = pipeline.evaluate(raw(), NOW)
        j.company_type = CT.HITECH
        with tempfile.TemporaryDirectory() as d:
            p = excel.build(os.path.join(d, "r.xlsx"), [j], [j])
            wb = load_workbook(p)
            for name in ("חדשות אנליסט", "מצטבר אנליסט"):
                ws = wb[name]
                header = [c.value for c in ws[1]]
                self.assertEqual(header[:3], ["תפקיד", "סוג חברה", "חברה"])
                self.assertEqual(len(header), 9)
                self.assertEqual(ws["B2"].value, CT.HITECH)
                self.assertEqual(ws.freeze_panes, "C2")
                self.assertEqual(ws.cell(row=2, column=8).hyperlink.target, j.url)


class PrivacyNoticeKeywords(unittest.TestCase):
    """A keyword that appears only in the privacy / CV-retention notice must not qualify the job (Swixx case)."""
    FIN = ("As a Finance Analyst you will own the monthly accounting close, budgeting and forecasting, "
           "variance analysis and management reporting in the ERP system. Strong Excel skills required.\n")

    def test_keyword_only_in_privacy_notice_is_ignored(self):
        desc = self.FIN + ("We will not keep your application after the recruitment process for a specific vacant "
                           "position, unless you provide explicit consent to keep your personal data in our database.")
        self.assertEqual(rules.find_keywords(desc), [])
        job, why, _ = pipeline.evaluate(raw(title="Finance Analyst", desc=desc), NOW)
        self.assertIsNone(job)
        self.assertEqual(why, "אין מילת מפתח בתיאור")

    def test_hebrew_privacy_notice_is_ignored(self):
        desc = self.FIN + "קורות החיים יישמרו במאגר הגיוס של החברה ולא יועברו לצד שלישי, בכפוף למדיניות הפרטיות ובמסד נתונים שלנו."
        self.assertEqual(rules.find_keywords(desc), [])

    def test_real_requirement_still_counts(self):
        desc = self.FIN + "Experience with SQL and large databases is an advantage. We respect your privacy."
        self.assertIn("SQL", rules.find_keywords(desc))
        self.assertIn("Database", rules.find_keywords(desc))

    def test_listed_job_removed_when_rescan_finds_no_keyword(self):
        job, _, _ = pipeline.evaluate(raw(), NOW)
        _, cum, _ = pipeline.update_cumulative({"jobs": []}, [job], [], NOW)
        state = {"jobs": [j.to_dict() for j in cum]}
        _, cum2, removed = pipeline.update_cumulative(state, [], [(job.key, None, None)], NOW)
        self.assertEqual((cum2, removed), ([], 1))


class RemoteLimitedToCountry(unittest.TestCase):
    """'Remote' whose JSON-LD limits applicants to another country is abroad (DealHub / NVIDIA case)."""

    def test_remote_us_is_foreign(self):
        from agent.textutil import jsonld_location
        jp = {"jobLocationType": "TELECOMMUTE", "applicantLocationRequirements": {"@type": "Country", "name": "United States"}}
        loc = jsonld_location(jp)
        self.assertEqual(loc, "Remote (United States)")
        self.assertEqual(classify(loc)[0], "foreign")
        jp["applicantLocationRequirements"] = {"@type": "State", "name": "Massachusetts, United States"}
        self.assertEqual(classify(jsonld_location(jp))[0], "foreign")

    def test_remote_israel_and_plain_remote_unchanged(self):
        from agent.textutil import jsonld_location
        jp = {"jobLocationType": "TELECOMMUTE", "applicantLocationRequirements": [{"@type": "Country", "name": "Israel"}]}
        self.assertEqual(classify(jsonld_location(jp))[0], "israel")
        self.assertEqual(jsonld_location({"jobLocationType": "TELECOMMUTE"}), "Remote")


class SearchQueriesAndStatisticians(unittest.TestCase):
    def test_search_queries_are_not_data_querying(self):  # Scooper case
        self.assertEqual(rules.find_keywords("בניית שאילתות חיפוש מורכבות בכלי ניטור"), [])
        self.assertEqual(rules.find_keywords("building complex search queries in monitoring tools"), [])
        self.assertTrue(rules.find_keywords("כתיבת שאילתות על נתוני המכירות"))
        self.assertIn("SQL", rules.find_keywords("search queries and SQL"))

    def test_statistician_titles_blocked(self):  # Claims Conference case
        for t in ["Statistical Programming Assistant", "Statistician", "סטטיסטיקאי/ת"]:
            self.assertFalse(rules.is_potential(t), t)
        self.assertTrue(rules.is_potential("Data Analyst"))


class AllJobsBoards(unittest.TestCase):
    """Free cards are read (also with an English title); subscribers-only cards are skipped and removed."""

    @staticmethod
    def _card(jid, board, title_class, title):
        return (f'<div class="{board}" id="job-box-container{jid}"><div class="{title_class}">'
                f'<a href="/Search/UploadSingle.aspx?JobID={jid}"><h2>{title}</h2></a></div></div>')

    def test_scan(self):
        import json
        from agent.sources import ScanContext, israeli_boards
        job_page = ('<script type="application/ld+json">' + json.dumps(
            {"@type": "JobPosting", "title": "Data Analyst", "description": DA_DESC,
             "hiringOrganization": {"name": "Acme"}}) + "</script>")
        cards = [self._card(1, "open-board", "job-content-top-title", "דאטה אנליסט"),
                 self._card(2, "open-board", "job-content-top-title-ltr", "Data Analyst"),
                 self._card(3, "organic-board", "job-content-top-title closed-job", "דאטה אנליסט"),
                 self._card(4, "organic-board", "job-content-top-title-ltr closed-job", "Data Analyst")]

        class FakeHttp:
            pages = 0

            def out_of_time(self):
                return False

            def get_text(self, url, **kw):
                if "UploadSingle" in url:
                    return job_page
                self.pages += 1
                return "".join(cards) if self.pages == 1 else ""

        ctx = ScanContext(FakeHttp(), NOW)
        queries, C.BOARD_QUERIES = C.BOARD_QUERIES, ["data analyst"]
        try:
            israeli_boards.scan_alljobs(ctx)
        finally:
            C.BOARD_QUERIES = queries
        self.assertEqual(sorted(r.job_id for r in ctx.raw_jobs), ["1", "2"])
        self.assertEqual(sorted(u[-1] for u in ctx.subscribers_only), ["3", "4"])


class SecretTelAvivBoard(unittest.TestCase):
    def test_scan_reads_cards_across_pages(self):
        import json
        from agent.sources import ScanContext, generic

        def row(slug, title, company, area):
            return (f'<div class="wpjb-grid-row"><div class="wpjb-col-title"><a href="https://jobs.secrettelaviv.com/job/{slug}/">'
                    f'{title}</a><span class="wpjb-sub">{company}</span></div><div class="wpjb-col-location">'
                    f'<span class="wpjb-glyphs">{area}</span></div></div>')
        pages = {generic.SECRET_TLV_URL: row("da-1", "Data Analyst", "Acme", "Tel Aviv/ Ramat Gan") +
                 row("dev-1", "Backend Developer", "Acme", "Tel Aviv/ Ramat Gan"),
                 generic.SECRET_TLV_URL + "page/2/": row("ba-1", "Business Analyst", "Beta", "Netanya")}
        job_page = ('<script type="application/ld+json">' + json.dumps(
            {"@type": "JobPosting", "title": "x", "description": DA_DESC, "datePosted": "2026-09-20"}) + "</script>")

        class FakeHttp:
            def out_of_time(self):
                return False

            def get_text(self, url, **kw):
                return job_page if "/job/" in url else pages.get(url, "")

        ctx = ScanContext(FakeHttp(), NOW)
        generic.scan_secret_tlv(ctx)
        self.assertEqual([(r.title, r.company, r.location) for r in ctx.raw_jobs],
                         [("Data Analyst", "Acme", "Tel Aviv/ Ramat Gan"), ("Business Analyst", "Beta", "Netanya")])
        job, _, _ = pipeline.evaluate(ctx.raw_jobs[0], NOW)
        self.assertIsNotNone(job)

    def test_same_job_elsewhere_is_not_repeated(self):
        def evaluated(source, url, loc):
            r = raw(url=url, loc=loc)
            r.source, r.company = source, "Port"
            return pipeline.evaluate(r, NOW)[0]
        ats_job = evaluated("Comeet", "https://www.comeet.com/jobs/port/1", "Ramat Gan, Israel")
        _, cum, _ = pipeline.update_cumulative({"jobs": []}, [ats_job], [], NOW)
        state = {"jobs": [j.to_dict() for j in cum]}
        secret_job = evaluated("Secret Tel Aviv", "https://jobs.secrettelaviv.com/job/da/", "Tel Aviv/ Ramat Gan")
        new, cum2, _ = pipeline.update_cumulative(state, [secret_job], [], NOW)
        self.assertEqual((new, len(cum2)), ([], 1))


class ComeetDetectionAndAdamTotal(unittest.TestCase):
    def test_comeet_written_in_different_ways(self):
        from agent.sources import ats
        cases = {
            "var api_url = 'https://www.comeet.co/careers-api/2.0/company/B3.006/positions/?token=3B6128EB22&details=true';"
            .replace("3B6128EB22", "3B6128EB2219FA019FA19FAB222166B22"): "B3.006|3B6128EB2219FA019FA19FAB222166B22",
            'COMEET.init({token:"5831B8F2C185832C182C181B8F319BB061089","company-uid":"85.003"})':
                "85.003|5831B8F2C185832C182C181B8F319BB061089",
            # a lower-case token of another service on the same page must not be taken
            '{"token":"ef0ce12b28b842ea926932b14ec317fd"} const COMPANY_UID = \'88.008\'; '
            'const TOKEN = \'88833303BB81998222022202220044403330\';': "88.008|88833303BB81998222022202220044403330",
            r'{\"positionUid\":\"9A.338\",\"companyUid\":\"F6.006\",\"token\":\"6F629C4DEC3EA60029C4029C40\"}':
                "F6.006|6F629C4DEC3EA60029C4029C40",
        }
        for html, expected in cases.items():
            self.assertIn(("api", expected), ats.find_comeet(html), html)

    def test_adamtotal_cards(self):
        from agent.sources import ScanContext, generic
        page = ('<div class="job-card-logo"><img alt="לוגו הראל ביטוח ופיננסים, כן מצטרפים"></div>'
                '<article class="job-card" data-job-title=" לאגף ארגון ושיטות Data Analyst">'
                '<div class="job-meta"><span><i class="fas fa-map-marker-alt"></i>גוש דן | בית מ.א.ה</span></div>'
                '<a class="job-detail-link" href="/Jobs/JobDetails?token=abc">לפרטים</a>'
                '<div class="description-text"><p>ניתוח מסדי נתונים גדולים, הסקת תובנות ובניית דוחות להנהלה. '
                'ניסיון ב SQL – חובה, ניסיון בטאבלו ובפייתון – יתרון</p></div></article>'
                '<article class="job-card" data-job-title="נציג/ת שירות לקוחות">'
                '<a class="job-detail-link" href="/Jobs/JobDetails?token=xyz">לפרטים</a></article>')

        class FakeHttp:
            def out_of_time(self):
                return False

            def get_text(self, url, **kw):
                return page

        ctx = ScanContext(FakeHttp(), NOW)
        generic.crawl(ctx, "https://career.adamtotal.co.il/?token=t-harel")
        self.assertEqual([(r.title, r.company, r.location) for r in ctx.raw_jobs],
                         [("לאגף ארגון ושיטות Data Analyst", "הראל ביטוח ופיננסים", "גוש דן | בית מ.א.ה")])
        job, why, _ = pipeline.evaluate(ctx.raw_jobs[0], NOW)
        self.assertIsNotNone(job, why)
        self.assertEqual(job.url, "https://career.adamtotal.co.il/Jobs/JobDetails?token=abc")

    def test_adamtotal_reads_every_page(self):  # Harel: 82 jobs on 4 pages, only page 1 was read
        from agent.sources import ScanContext, generic

        def card(i):
            return (f'<article class="job-card" data-job-title="Data Analyst {i}">'
                    f'<a class="job-detail-link" href="/Jobs/JobDetails?token=j{i}">לפרטים</a>'
                    f'<div class="description-text">SQL</div></article>')

        nav = ''.join(f'<a href="/Home/Index?page={p}&token=t">{p}</a>' for p in (1, 2, 3))
        pages = {1: card(1) + card(2) + nav, 2: card(3) + nav, 3: card(4) + nav}
        fetched = []

        class FakeHttp:
            def out_of_time(self):
                return False

            def get_text(self, url, **kw):
                fetched.append(url)
                m = generic.ADAMTOTAL_PAGE_RE.search(url)
                return pages[int(m.group(1)) if m else 1]

        ctx = ScanContext(FakeHttp(), NOW)
        generic.crawl(ctx, "https://career.adamtotal.co.il/?token=t")
        self.assertEqual([r.title for r in ctx.raw_jobs], [f"Data Analyst {i}" for i in (1, 2, 3, 4)])
        self.assertEqual(len(fetched), 3)  # page 1 once, then pages 2 and 3 - never twice

    def test_company_site_readers(self):  # Elbit, Discount (Oracle), HOT, 555, FIBI
        import json as _json
        from agent.sources import ScanContext, generic
        desc = "<p>Analyze data, build dashboards and reports with SQL and Tableau for stakeholders.</p>"
        oracle_list = {"items": [{"TotalJobsCount": 1, "requisitionList": [
            {"Id": "77", "Title": "אנליסט/ית נתונים", "PostedDate": "2026-09-20", "PrimaryLocation": "ישראל"}]}]}
        oracle_job = {"items": [{"ExternalDescriptionStr": desc, "ExternalPostedStartDate": "2026-09-20T10:00:00+00:00",
                                 "workLocation": [{"TownOrCity": "תל אביב"}]}]}
        responses = {
            "elbitsystemscareer.com/cron/jobs.json": [
                {"jobId": 1, "jobTitle": "Data Analyst", "status": 1, "area": "Sharon", "openDate": "2026-09-20",
                 "description": html.escape(desc)},
                {"jobId": 2, "jobTitle": "Data Analyst North", "status": 1, "area": "North", "description": desc}],
            "recruitingCEJobRequisitions": oracle_list, "recruitingCEJobRequisitionDetails": oracle_job,
            "MarketingJob/GetJobs": {"data": {"vacanciesDetails": [
                {"vacancyName": "JB-1", "jobTitle": "Data Analyst", "location": "יקום", "briefDescription": desc},
                {"vacancyName": "JB-2", "jobTitle": "BI Analyst", "location": "יקום", "briefDescription": desc}]}},
            "555.co.il": ''.join(
                f'<div class="filtr-item"><div class="career-title">{t}</div><a class="more-link" id="position_info_{c}">'
                f'</a><div class="career-extra">{desc}</div></div>'
                for t, c in [("Data Analyst", "JB-9"), ("Data Analyst", "JB-9"), ("BI Analyst", "JB-8")]),
            "jobsfibi": '<ul class="article-references"><li><a href="#section_a1">Data Analyst</a></li></ul>'
                        f'<div id="section_a1">{desc}</div>',
            "jobsmataf": '<ul class="article-references"></ul>',
        }

        class FakeResp:
            def __init__(self, data):
                self.data = data

            def json(self):
                return self.data

        class FakeHttp:
            def out_of_time(self):
                return False

            def _find(self, url):
                return next(v for k, v in responses.items() if k in url)

            def get_json(self, url, **kw):
                return self._find(url)

            def get_text(self, url, **kw):
                v = self._find(url)
                return v if isinstance(v, str) else _json.dumps(v)

            def post(self, url, **kw):
                return FakeResp(self._find(url))

        ctx = ScanContext(FakeHttp(), NOW)
        for link in ["https://elbitsystemscareer.com/", "https://www.discountbank.co.il/jobs/#he/sites/CX_3001",
                     "https://www.hot.net.il/heb/careersearch/", "https://www.555.co.il/about/career.html#jobs",
                     "https://www.fibi.co.il/private/general/about/jobs/"]:
            generic.crawl(ctx, link)
        self.assertTrue(all(s.status == "הצלחה" for s in ctx.statuses), [(s.site, s.error) for s in ctx.statuses])
        got = {(r.source, r.title): r for r in ctx.raw_jobs}
        self.assertEqual(len(ctx.raw_jobs), 8)  # the 555 job listed twice is read once
        self.assertEqual(len({pipeline.job_keys(pipeline.evaluate(r, NOW)[0])[0] for r in ctx.raw_jobs
                              if r.source != "Elbit Systems" or r.location != "צפון"}), 7)
        self.assertEqual(got[("Elbit Systems", "Data Analyst")].url, "https://elbitsystemscareer.com/job/?jid=1")
        self.assertIn("dashboards", got[("Elbit Systems", "Data Analyst")].description)  # escaped HTML decoded
        self.assertEqual(pipeline.evaluate(got[("Elbit Systems", "Data Analyst North")], NOW)[1],
                         "מיקום: אזור הצפון / North")
        for r in ctx.raw_jobs:
            if r.location != "צפון":
                job, why, _ = pipeline.evaluate(r, NOW)
                self.assertIsNotNone(job, (r.source, r.title, why))
        self.assertEqual(got[("בנק דיסקונט", "אנליסט/ית נתונים")].location, "תל אביב")

    def test_several_adamtotal_boards_are_all_scanned(self):  # Harel, Altshuler Shaham, Migdal
        with tempfile.TemporaryDirectory() as d:
            old = C.USER_SOURCES_DIR
            C.USER_SOURCES_DIR = d
            try:
                with open(os.path.join(d, "a.txt"), "w", encoding="utf-8") as f:
                    f.write("https://career.adamtotal.co.il/?token=harel\n"
                            "https://career.adamtotal.co.il?token=altshuler\n"
                            "https://career.adamtotal.co.il/?token=harel\n")
                links = pipeline.read_user_links()
            finally:
                C.USER_SOURCES_DIR = old
        self.assertEqual(links, ["https://career.adamtotal.co.il/?token=harel",
                                 "https://career.adamtotal.co.il?token=altshuler"])


if __name__ == "__main__":
    unittest.main()


class JdCorpusTests(unittest.TestCase):
    """English data-analyst descriptions kept for the english-teacher app (agent/jd_corpus.py)."""
    EN = "We are looking for a Data Analyst to build dashboards, define KPIs and work with stakeholders. " * 4
    HE = "אנחנו מחפשים אנליסט/ית דאטה לבניית דשבורדים והגדרת מדדים מול בעלי עניין בחברה. " * 4

    def raw(self, title, text, source="LinkedIn"):
        return RawJob(title=title, company="X", source=source, url="https://www.linkedin.com/jobs/view/1",
                      description=text, job_id=title)

    def test_wanted(self):
        from agent import jd_corpus
        self.assertTrue(jd_corpus.wanted(self.raw("Senior Data Analyst", self.EN)))
        self.assertTrue(jd_corpus.wanted(self.raw("BI Developer & Analyst", self.EN)))
        self.assertFalse(jd_corpus.wanted(self.raw("Data Analyst", self.HE)))           # Hebrew ad
        self.assertFalse(jd_corpus.wanted(self.raw("Financial Analyst", self.EN)))      # not a data role
        self.assertFalse(jd_corpus.wanted(self.raw("Data Engineer", self.EN)))          # not an analyst
        self.assertFalse(jd_corpus.wanted(self.raw("Data Analyst", self.EN, "Drushim")))  # LinkedIn only

    def test_update_keeps_recent_and_dedupes(self):
        from agent import jd_corpus
        with tempfile.TemporaryDirectory() as d:
            old = jd_corpus.FILE
            jd_corpus.FILE = os.path.join(d, "jd.json")
            try:
                self.assertEqual(jd_corpus.update([self.raw("Data Analyst", self.EN)], date(2026, 9, 1)), 1)
                self.assertEqual(jd_corpus.update([self.raw("Data Analyst", self.EN)], date(2026, 9, 2)), 0)
                self.assertEqual(jd_corpus.update([self.raw("Product Analyst", self.EN)], date(2026, 12, 1)), 1)
                ids = [j["id"] for j in jd_corpus.load()["jobs"]]
                self.assertEqual(ids, ["Product Analyst"])  # the September one is older than 60 days
            finally:
                jd_corpus.FILE = old
