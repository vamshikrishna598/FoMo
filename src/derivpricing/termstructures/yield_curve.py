import io
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta
from urllib.request import urlopen

import numpy as np
import pandas as pd
import requests
from scipy.interpolate import CubicSpline


class YieldCurve:
    def __init__(self,record_date=None):
        if isinstance(record_date, str) and record_date.startswith(("http://", "https://")):
            self.record_date = None
            self.labels = []
            self.maturities = []
            self.rates = []
            self._fetch_csv_curve(record_date)
            self.rates_df = pd.DataFrame({
                'Label': self.labels,
                'Maturity': self.maturities,
                'Rate': self.rates
            })
            return
        if record_date is None:
            # fetch_treasury_yield_curve() will use the latest available entry.
            self.record_date = None
        else:
            requested_date = datetime.strptime(str(record_date), "%Y-%m-%d").date()

            # Treasury data is not published on weekends; use the preceding Friday.
            if requested_date.weekday() == 5:  # Saturday
                requested_date -= timedelta(days=1)
            elif requested_date.weekday() == 6:  # Sunday
                requested_date -= timedelta(days=2)

            self.record_date = requested_date.isoformat()
        self.labels = []
        self.maturities = []
        self.rates = []
        self.fetch_treasury_yield_curve()
        self.rates_df = pd.DataFrame({
            'Label': self.labels,
            'Maturity': self.maturities,
            'Rate': self.rates
        })

    def _fetch_csv_curve(self, source):
        with urlopen(source, timeout=15) as response:
            data = response.read()
        frame = pd.read_csv(io.BytesIO(data))
        frame.columns = frame.columns.str.strip()
        if frame.empty:
            raise ValueError("No yield curve rows found.")

        row = frame.iloc[-1]
        labels = []
        maturities = []
        rates = []
        unit_to_years = {
            "mo": 1 / 12,
            "month": 1 / 12,
            "yr": 1,
            "year": 1,
        }
        for column in frame.columns:
            lowered = str(column).strip().lower()
            if lowered == "date":
                continue
            parts = lowered.replace("months", "month").replace("years", "year").split()
            if len(parts) != 2:
                continue
            try:
                amount = float(parts[0])
                unit = parts[1].rstrip("s")
                maturity = amount * unit_to_years.get(unit, 1.0)
                value = float(row[column])
            except (TypeError, ValueError):
                continue
            if np.isfinite(value):
                labels.append(str(column).strip())
                maturities.append(maturity)
                rates.append(round(value / 100.0, 12))

        if not maturities:
            raise ValueError("No Treasury maturity columns found.")
        order = np.argsort(maturities)
        self.labels = [labels[index] for index in order]
        self.maturities = np.asarray([maturities[index] for index in order], dtype=float)
        self.rates = np.asarray([rates[index] for index in order], dtype=float)

    def treasury_data(self):
        return {float(maturity): float(rate) for maturity, rate in zip(self.maturities, self.rates)}

    def get_interest_rate(self, maturity):
        maturity = float(maturity)
        if not np.isfinite(maturity):
            raise ValueError("Maturity must be finite.")
        if not self.maturities.size:
            raise ValueError("No yield curve data is available.")
        if maturity < self.maturities[0] or maturity > self.maturities[-1]:
            raise ValueError(
                f"Maturity must be between {self.maturities[0]} and {self.maturities[-1]} years."
            )
        return float(np.interp(maturity, self.maturities, self.rates))

    def fetch_treasury_yield_curve(self, year: int = None):
        """
        Pulls the full Daily Treasury Par Yield Curve directly from 
        the official U.S. Treasury XML data feed.
        """
        if year is None:
            year = (
                int(self.record_date[:4])
                if self.record_date is not None
                else datetime.now().year
            )
        url = f"https://home.treasury.gov/resource-center/data-chart-center/interest-rates/pages/xml?data=daily_treasury_yield_curve&field_tdr_date_value={year}"
        headers = {
            'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64)'
        }
        
        response = requests.get(url, headers=headers, timeout=10)
        response.raise_for_status()
        
        # Parse XML response
        root = ET.fromstring(response.content)
        
        # XML namespaces used by U.S. Treasury OData feed
        namespaces = {
            'atom': 'http://www.w3.org/2005/Atom',
            'm': 'http://schemas.microsoft.com/ado/2007/08/dataservices/metadata',
            'd': 'http://schemas.microsoft.com/ado/2007/08/dataservices'
        }
        
        # Find all entries (days)
        entries = root.findall('atom:entry', namespaces)
        if not entries:
            raise ValueError(f"No yield curve entries found for year {year}.")
            
        # Get the latest available day (last entry element)
        latest_entry = entries[-1]
        properties = latest_entry.find('atom:content/m:properties', namespaces)
        
        record_date = properties.find('d:NEW_DATE', namespaces).text[:10]
        
        # Map XML fields to tenor labels and maturity fractions (T in years)
        tenor_map = {
            'BC_1MONTH':  ('1M',  1.0 / 12.0),
            'BC_2MONTH':  ('2M',  2.0 / 12.0),
            'BC_3MONTH':  ('3M',  3.0 / 12.0),
            'BC_4MONTH':  ('4M',  4.0 / 12.0),
            'BC_6MONTH':  ('6M',  6.0 / 12.0),
            'BC_1YEAR':   ('1Y',  1.0),
            'BC_2YEAR':   ('2Y',  2.0),
            'BC_3YEAR':   ('3Y',  3.0),
            'BC_5YEAR':   ('5Y',  5.0),
            'BC_7YEAR':   ('7Y',  7.0),
            'BC_10YEAR':  ('10Y', 10.0),
            'BC_20YEAR':  ('20Y', 20.0),
            'BC_30YEAR':  ('30Y', 30.0)
        }
        
        labels = []
        maturities = []
        rates = []
        
        for tag, (label, t) in tenor_map.items():
            node = properties.find(f'd:{tag}', namespaces)
            if node is not None and node.text:
                labels.append(label)
                maturities.append(t)
                rates.append(float(node.text) / 100.0) # Convert percentage to decimal
                
        self.record_date = record_date
        self.labels = labels
        self.maturities = np.array(maturities)
        self.rates = np.array(rates)
    def get_interpolated_rate(self, tenor: float = None):
        if tenor is None:
            print("Returning all rates as no specific tenor was provided.")
            return self.rates
        try:
            tenor = float(tenor)
        except (TypeError, ValueError) as exc:
            raise TypeError("tenor must be a numeric value in years.") from exc

        if self.maturities.size < 4:
            raise ValueError("At least four maturity points are required.")

        if not self.maturities[0] <= tenor <= self.maturities[-1]:
            raise ValueError(
                f"Tenor must be between {self.maturities[0]} and "
                f"{self.maturities[-1]} years."
            )


        spline = CubicSpline(self.maturities, self.rates)
        return float(spline(tenor))
    def plot_yield_curve(self):
        import matplotlib.pyplot as plt

        if self.maturities.size < 4:
            raise ValueError("At least four maturity points are required.")

        spline = CubicSpline(self.maturities, self.rates)

        smooth_maturities = np.linspace(
            self.maturities[0],
            self.maturities[-1],
            500
        )
        smooth_rates = spline(smooth_maturities)

        # Use evenly spaced positions for categorical tenor labels.
        x_positions = np.arange(len(self.labels))
        smooth_x = np.interp(
            smooth_maturities,
            self.maturities,
            x_positions
        )

        plt.figure(figsize=(10, 6))
        plt.plot(
            smooth_x,
            smooth_rates,
            label="Cubic spline interpolation"
        )
        plt.scatter(
            x_positions,
            self.rates,
            color="red",
            zorder=3,
            label="Treasury rates"
        )

        plt.xticks(x_positions, self.labels)
        plt.xlabel("Tenor")
        plt.ylabel("Yield")
        plt.title(f"Yield Curve as of {self.record_date}")
        plt.grid(True)
        plt.legend()
        plt.tight_layout()
        plt.show()