import unittest

from shop.calc import order_total


class OrderTotalTest(unittest.TestCase):
    def test_no_discount(self):
        self.assertEqual(order_total([(10.0, 2)]), 24.0)

    def test_discount_comes_off_before_tax(self):
        # 20.00, less 10% = 18.00, plus 20% tax = 21.60
        self.assertEqual(order_total([(10.0, 2)], discount=0.1), 21.6)


if __name__ == "__main__":
    unittest.main()
