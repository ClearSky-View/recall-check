"""Run: python3 -m unittest test_build_index -v   (formats below are from real recall pages)"""
import unittest
import build_index as b


def codes(text, labelled=True):
    return tuple(sorted(s) for s in b.extract_codes(text, labelled))


class Codes(unittest.TestCase):
    def test_spaced_upca(self):
        self.assertEqual(codes("0 61200 01988 9"), (["0061200019889"], [], []))

    def test_ean13(self):
        self.assertEqual(codes("4 006542 004007"), (["4006542004007"], [], []))

    def test_inner_and_outer(self):
        got = codes("Outer: 0 63211 26821 8\nInner: 0 63211 26813 3")
        self.assertEqual(got[0], ["0063211268133", "0063211268218"])

    def test_two_codes_separated_by_space(self):
        got = codes("0 61200 01988 9 0 61200 01984 1")
        self.assertEqual(got[0], ["0061200019841", "0061200019889"])

    def test_case_code_gives_inferred_unit(self):
        exact, inferred, _ = codes("1 00 63211 24722 7")
        self.assertEqual(exact, [])
        self.assertEqual(len(inferred), 1)
        self.assertTrue(inferred[0].startswith("006321124722") and b.valid(inferred[0]))

    def test_none_and_bad_checksum(self):
        self.assertEqual(codes("None"), ([], [], []))
        self.assertEqual(codes("0 61200 01988 8"), ([], ["0061200019889"], []))
        self.assertEqual(codes("UPC 0 61200 01988 8", False), ([], [], []))

    def test_weighed_item_prefix(self):
        self.assertEqual(codes("Starts with 0 212345")[2], ["0212345"])
        self.assertEqual(codes("Starting with\n0 200440")[2], ["0200440"])
        self.assertEqual(codes("Starts with 212345")[2], ["0212345"])

    def test_prose_needs_valid_code(self):
        self.assertEqual(codes("Cleaner (UPC: 4901301036155)", False)[0], ["4901301036155"])
        self.assertEqual(codes("Call 1-800-555-0199 today", False), ([], [], []))

    def test_upce(self):
        self.assertEqual(b.expand_upce("04252614"), "042100005264")


class Page(unittest.TestCase):
    def test_table(self):
        page = ('<section class="ar-affected-products ar-section"><h2>Affected products</h2><p>Intro</p>'
                '<table><tr><th>Brand</th><th>UPC</th></tr><tr><td data-label="Brand"><p>A &amp; B</p></td>'
                '<td data-label="UPC"><p>0 61200 01988 9</p></td></tr></table></section><p>after</p>')
        got = b.parse_page(page)
        self.assertEqual(got["text"], "Intro")
        self.assertEqual(b.index_rows(got), [{"c": [["Brand", "A & B"], ["UPC", "0 61200 01988 9"]],
                                        "g": ["0061200019889"]}])

    def test_old_layout(self):
        page = ('<main><h2>Affected products</h2><h3>Glue</h3><p>Identified by UPC code 74891 01400.</p>'
                '<table><tr><th>Item</th><th>UPC</th></tr><tr><td>Tube</td><td>0 61200 01988 9</td></tr></table>'
                '<h3>Hazard identified</h3><p>Call 0 61200 01984 1</p></main>')
        rows = b.index_rows(b.parse_page(page))
        self.assertEqual(rows[0], {"c": [["Item", "Tube"], ["UPC", "0 61200 01988 9"]], "g": ["0061200019889"]})
        self.assertEqual(rows[1]["h"], ["0074891014002"])
        self.assertEqual(len(rows), 2)


if __name__ == "__main__":
    unittest.main()
