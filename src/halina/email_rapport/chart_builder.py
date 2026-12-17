import asyncio
import datetime
import logging
from typing import List, Dict, Union, Optional, Tuple

import numpy as np
import plotly.graph_objects as go
from scipy.ndimage import gaussian_filter1d
from scipy.stats import gaussian_kde
from pyaraucaria.ephemeris import calculate_sun_rise_set

from halina.email_rapport.data_collector_classes.clouds_point import CloudsPoint
from halina.email_rapport.data_collector_classes.fwhm_point import FwhmPoint
from halina.email_rapport.data_collector_classes.phot_zero_point import PhotZeroPoint
from halina.email_rapport.data_collector_classes.power_point import PowerPoint
from halina.email_rapport.data_collector_classes.quality_qmap_point import QualityQmapPoint
from halina.email_rapport.data_collector_classes.weather_point import WeatherPoint

logger = logging.getLogger(__name__.rsplit('.')[-1])


class ChartBuilder:
    _SCALE_MARGIN = 0.5
    _WIND_AREA2 = 14  # wind speed red area
    _WIND_AREA1 = 11  # wind speed yellow area
    _MARGIN_DICT = dict(l=40, r=20, t=28, b=35)
    _HEIGHT = 200
    _WIDTH = 700
    _POWER = {
        'state_of_charge': {'color': '#0000FF', 'name': 'Battery [%]'},
        'solar_power': {'color': '#FFA500', 'name': 'Solar [W]'},
        'power_consume': {'color': '#7CFC00', 'name': 'Consume [W]'}
    }
    # the same colours as oca_monitor clouds chart
    _CLOUDS_YELLOW_COLOR = '#f6ce46'
    _CLOUDS_RED_COLOR = '#ea4d3d'
    _CLOUDS_MAX_GAP = datetime.timedelta(minutes=15)  # longer gaps break the areas
    _DENSITY_POINTS = 200
    _DENSITY_TO_HOUR = 19  # top of every density reaches this hour (from the start of the chart, next to the scale)
    _DENSITY_WIDTH = 0.125  # part of the chart width taken by the highest density, if the hour is out of the chart
    _DENSITY_ALPHA = 0.12  # fill of the density
    _DENSITY_LINE_WIDTH = 1  # outline of the density
    _DENSITY_LABEL_FONT_SIZE = 9  # value at the top of the density
    _DENSITY_LABEL_GAP = 0.1  # minimal distance between the values at the tops, part of the values range
    # Sun marks: golden gradient of the Sun before the sunset (after the sunrise), then a twilight band from 0 deg
    # to -18 deg and a darker night band
    _TWILIGHT_ALT = -18
    _TWILIGHT_COLOR = '#64b5f6'
    _TWILIGHT_ALPHA = 0.25
    _NIGHT_COLOR = '#1a237e'
    _NIGHT_ALPHA = 0.07
    _SUN_COLOR = '#f5b800'
    _SUN_ALPHA = 0.15
    _SUN_TIME = datetime.timedelta(minutes=45)
    _LEGEND_FONT_SIZE = 10  # plotly default 12
    _SUN_STEPS = 20

    def __init__(self):
        self._title: str = "Weather"
        self._data_weather: List[WeatherPoint] = []
        self._image_wind_byte = None
        self._image_temperature_byte = None
        self._image_humidity_byte = None
        self._image_pressure_byte = None
        self._image_fwhm_byte = None
        self._image_quality_qmap_byte = None
        self._image_phot_zero_byte = None
        self._image_power_byte = None
        self._image_clouds_byte = None
        self._timezone_axes = 0
        self._data_fwhm: Dict[str, Dict[str, Union[str, List[FwhmPoint]]]] = {}
        self._data_quality_qmap: Dict[str, Dict[str, Union[str, List[QualityQmapPoint]]]] = {}
        self._data_phot_zero: Dict[str, Dict[str, Union[str, List[PhotZeroPoint]]]] = {}
        self._data_power: List[PowerPoint] = []
        self._data_clouds: List[CloudsPoint] = []
        self._site: Optional[Tuple[float, float, float]] = None  # lat, lon, elev
        self._sun_marks: List[Tuple[datetime.datetime, datetime.datetime, str, float]] = []

    def get_image_wind_byte(self):
        return self._image_wind_byte

    def get_image_temperature_byte(self):
        return self._image_temperature_byte

    def get__image_humidity_byte(self):
        return self._image_humidity_byte

    def get_image_pressure_byte(self):
        return self._image_pressure_byte

    def get_image_fwhm_byte(self):
        return self._image_fwhm_byte

    def get_image_quality_qmap_byte(self):
        return self._image_quality_qmap_byte

    def get_image_phot_zero_byte(self):
        return self._image_phot_zero_byte

    def get_image_power_byte(self):
        return self._image_power_byte

    def get_image_clouds_byte(self):
        return self._image_clouds_byte

    def set_data_weather(self, data_weather: List[WeatherPoint]) -> None:
        self._data_weather = data_weather

    def set_data_power(self, data_power: List[PowerPoint]) -> None:
        self._data_power = data_power

    def set_data_fwhm(self, data_fwhm: Dict[str, Dict[str, Union[str, List[FwhmPoint]]]]) -> None:
        self._data_fwhm = data_fwhm

    def set_data_quality_qmap(self, data_quality_qmap: Dict[str, Dict[str, Union[str, List[QualityQmapPoint]]]]) -> None:
        self._data_quality_qmap = data_quality_qmap

    def set_data_phot_zero(self, data_phot_zero: Dict[str, Dict[str, Union[str, List[PhotZeroPoint]]]]) -> None:
        self._data_phot_zero = data_phot_zero

    def set_site(self, lat: Optional[float], lon: Optional[float], elev: Optional[float]) -> None:
        if lat is None or lon is None or elev is None:
            self._site = None
        else:
            self._site = (lat, lon, elev)

    def set_data_clouds(self, data_clouds: List[CloudsPoint]) -> None:
        self._data_clouds = data_clouds

    def data_weather(self, data_weather: List[WeatherPoint]):
        self.set_data_weather(data_weather=data_weather)
        return self

    @staticmethod
    def hex_to_rgba(hex_color: str, alpha: float) -> str:
        hex_color = hex_color.lstrip("#")
        r = int(hex_color[0:2], 16)
        g = int(hex_color[2:4], 16)
        b = int(hex_color[4:6], 16)
        return f"rgba({r},{g},{b},{alpha})"

    @staticmethod
    def _spread_labels(values: List[float], min_gap: float) -> List[float]:
        """
        Positions of the labels: as close to the values as possible, but at least min_gap apart.
        Close labels are pushed apart symmetrically around their values.

        :param values: positions of the values
        :param min_gap: minimal distance between the labels
        :return: positions of the labels, in the order of values
        """
        order = sorted(range(len(values)), key=lambda i: values[i])
        # groups of labels which touch each other: [first index in order, last index in order, start position]
        groups = []
        for k, i in enumerate(order):
            groups.append([k, k, values[i]])
            # merge with the previous groups while they overlap
            while len(groups) > 1:
                prev, last = groups[-2], groups[-1]
                if prev[2] + (prev[1] - prev[0] + 1) * min_gap <= last[2]:
                    break
                first, end = prev[0], last[1]
                # group centered on the mean of its values
                mean = sum(values[order[j]] for j in range(first, end + 1)) / (end - first + 1)
                groups[-2:] = [[first, end, mean - (end - first) * min_gap / 2]]
        result = [0.0] * len(values)
        for first, end, pos in groups:
            for j in range(first, end + 1):
                result[order[j]] = pos + (j - first) * min_gap
        return result

    def add_densities(self, fig: go.Figure, data: Dict[str, Dict[str, Union[str, List[float]]]],
                      start: datetime.datetime, end: datetime.datetime, mark_max: bool = False) -> None:
        """
        Add transparent density curves (gaussian KDE) of the values of each telescope, they grow from the left edge
        of the chart (the scale). Every curve is normalized to its own maximum, so the top of each curve reaches
        _DENSITY_TO_HOUR, no matter how many values the telescope has.

        :param fig: chart to add densities
        :param data: {tel: {'color': color, 'values': values}}
        :param start: start of the chart time axis
        :param end: end of the chart time axis
        :param mark_max: add a thin horizontal line from the scale to the top of each curve, with the value
            at the top (format x.x)
        """
        density_to = start.replace(hour=self._DENSITY_TO_HOUR, minute=0, second=0, microsecond=0)
        if start < density_to < end:
            density_width = (density_to - start) / (end - start)
        else:
            density_width = self._DENSITY_WIDTH
        all_values = []
        for _tel_dat in data.values():
            all_values += [v for v in _tel_dat['values'] if v is not None and np.isfinite(v)]
        if not all_values:
            return
        grid = np.linspace(min(all_values), max(all_values), self._DENSITY_POINTS)
        maxima = []
        for _tel, _tel_dat in data.items():
            values = [v for v in _tel_dat['values'] if v is not None and np.isfinite(v)]
            try:
                density = gaussian_kde(values)(grid)
            except (ValueError, np.linalg.LinAlgError):
                # too few or identical values
                continue
            if not np.isfinite(density.max()) or density.max() <= 0:
                continue
            density = density / density.max()  # top of every curve = 1 -> _DENSITY_TO_HOUR
            maxima.append((float(grid[np.argmax(density)]), _tel, _tel_dat['color']))
            fig.add_trace(go.Scatter(
                x=density,
                y=grid,
                xaxis="x2",
                name=_tel,
                showlegend=False,
                mode="lines",
                fill="tozerox",
                fillcolor=self.hex_to_rgba(hex_color=_tel_dat['color'], alpha=self._DENSITY_ALPHA),
                line=dict(color=_tel_dat['color'], width=self._DENSITY_LINE_WIDTH)
            ))
        if not maxima:
            return
        if mark_max:
            label_y = self._spread_labels(values=[m[0] for m in maxima],
                                          min_gap=(grid[-1] - grid[0]) * self._DENSITY_LABEL_GAP)
            for (value_max, _tel, color), y in zip(maxima, label_y):
                fig.add_trace(go.Scatter(
                    x=[0, 1],
                    y=[value_max, value_max],
                    xaxis="x2",
                    name=_tel,
                    showlegend=False,
                    mode="lines",
                    line=dict(color=color, width=0.7)
                ))
                # label may be moved up or down from the line, so labels of close maxima do not overlap
                fig.add_trace(go.Scatter(
                    x=[1],
                    y=[y],
                    xaxis="x2",
                    name=_tel,
                    showlegend=False,
                    mode="text",
                    text=[f"{value_max:.1f}"],
                    textposition="middle right",
                    textfont=dict(color=color, size=self._DENSITY_LABEL_FONT_SIZE),
                    hoverinfo="skip"
                ))
        fig.update_layout(
            xaxis2=dict(
                overlaying="x",
                range=[0, 1 / density_width],
                visible=False
            )
        )

    def _calc_sun_marks(self, start: datetime.datetime, end: datetime.datetime) -> None:
        """
        Calculate bands marking the evening and the morning: golden gradient growing to the sunset (and fading
        after the sunrise), a twilight band from the sunset to -18 deg (and from -18 deg to the sunrise) and
        a darker night band between.
        """
        self._sun_marks = []
        if self._site is None:
            return
        lat, lon, elev = self._site
        try:
            sunset = calculate_sun_rise_set(date=start, horiz_height=0, sunrise=False,
                                            latitude=lat, longitude=lon, elevation=elev)
            dusk = calculate_sun_rise_set(date=start, horiz_height=self._TWILIGHT_ALT, sunrise=False,
                                          latitude=lat, longitude=lon, elevation=elev)
            dawn = calculate_sun_rise_set(date=start, horiz_height=self._TWILIGHT_ALT, sunrise=True,
                                          latitude=lat, longitude=lon, elevation=elev)
            sunrise = calculate_sun_rise_set(date=start, horiz_height=0, sunrise=True,
                                             latitude=lat, longitude=lon, elevation=elev)
        except Exception as e:
            logger.warning(f"Can not calculate sun events: {e}")
            return
        if None in (sunset, dusk, dawn, sunrise) or not (start <= sunset < dusk < dawn < sunrise <= end):
            logger.warning(f"Sun events out of the chart: {sunset} {dusk} {dawn} {sunrise}")
            return
        self._sun_marks.append((sunset, dusk, self._TWILIGHT_COLOR, self._TWILIGHT_ALPHA))
        self._sun_marks.append((dusk, dawn, self._NIGHT_COLOR, self._NIGHT_ALPHA))
        self._sun_marks.append((dawn, sunrise, self._TWILIGHT_COLOR, self._TWILIGHT_ALPHA))
        step = self._SUN_TIME / self._SUN_STEPS
        for n in range(self._SUN_STEPS):
            alpha = self._SUN_ALPHA * (1 - n / self._SUN_STEPS)
            self._sun_marks.append((sunset - (n + 1) * step, sunset - n * step, self._SUN_COLOR, alpha))
            self._sun_marks.append((sunrise + n * step, sunrise + (n + 1) * step, self._SUN_COLOR, alpha))

    def add_sun_marks(self, fig: go.Figure) -> None:
        for x0, x1, color, alpha in self._sun_marks:
            fig.add_vrect(x0=x0, x1=x1, fillcolor=color, opacity=alpha, line_width=0, layer="below")

    async def build(self) -> None:
        tim_ax = self._timezone_axes
        if not self._data_weather:
            return None
        # TODO if creating plot will take to much time, should think about run it in multiprocessing
        #  (not recognised implementation) or thread (dificult to implement)
        weather_hours = []
        winds = []
        temperatures = []
        humiditys = []
        pressures = []

        max_wind = 0
        start = datetime.datetime.now(datetime.timezone.utc)
        for dat in self._data_weather:
            if max_wind < dat.wind:
                max_wind = dat.wind
            weather_hours.append(dat.date)
            winds.append(dat.wind)
            temperatures.append(dat.temperature)
            humiditys.append(dat.humidity)
            pressures.append(dat.pressure)

        stop = datetime.datetime.now(datetime.timezone.utc)
        logger.info(f"preparing data for plots completed. Process takes: {(stop - start).total_seconds()}")
        self._calc_sun_marks(start=weather_hours[0], end=weather_hours[-1])
        start = datetime.datetime.now(datetime.timezone.utc)
        if max_wind > ChartBuilder._WIND_AREA2:
            wind_red_area_top = max_wind + ChartBuilder._SCALE_MARGIN
        else:
            wind_red_area_top = ChartBuilder._WIND_AREA2 + ChartBuilder._SCALE_MARGIN

        # wind
        fig_wind = go.Figure(layout_yaxis_range=[0, wind_red_area_top])
        fig_wind.update_layout(
            title_text='<b>Wind [m/s]</b>', title_x=0.5,
            # xaxis_title=f"<b>UTC{'+' if tim_ax >= 0 else ''}{tim_ax}</b>",
            width=self._WIDTH,
            height=self._HEIGHT,
            margin=self._MARGIN_DICT
        )
        fig_wind.add_trace(go.Scatter(x=weather_hours, y=winds))
        fig_wind.add_hrect(y0=ChartBuilder._WIND_AREA1, y1=ChartBuilder._WIND_AREA2,
                           line_width=0, fillcolor="yellow", opacity=0.2)
        fig_wind.add_hrect(y0=ChartBuilder._WIND_AREA2, y1=wind_red_area_top,
                           line_width=0, fillcolor="red", opacity=0.2)
        self.add_sun_marks(fig=fig_wind)
        self._image_wind_byte = fig_wind.to_image(format="png")
        await asyncio.sleep(0)

        # temperature
        fig_temperature = go.Figure()
        fig_temperature.update_layout(
            title_text='<b>Temperature [C]</b>', title_x=0.5,
            # xaxis_title=f"<b>UTC{'+' if tim_ax >= 0 else ''}{tim_ax}</b>",
            width=self._WIDTH,
            height=self._HEIGHT,
            margin=self._MARGIN_DICT
            )
        fig_temperature.add_trace(go.Scatter(x=weather_hours, y=temperatures))
        self.add_sun_marks(fig=fig_temperature)
        self._image_temperature_byte = fig_temperature.to_image(format="png")
        await asyncio.sleep(0)

        # humidity
        fig_humidity = go.Figure()
        fig_humidity.update_layout(
            title_text='<b>Humidity [%]</b>', title_x=0.5,
            # xaxis_title=f"<b>UTC{'+' if tim_ax >= 0 else ''}{tim_ax}</b>",
            width=self._WIDTH,
            height=self._HEIGHT,
            margin=self._MARGIN_DICT
            )
        fig_humidity.add_trace(go.Scatter(x=weather_hours, y=humiditys))
        self.add_sun_marks(fig=fig_humidity)
        self._image_humidity_byte = fig_humidity.to_image(format="png")
        await asyncio.sleep(0)
        logger.info(f"Chart humidity done")

        # pressure
        fig_pressure = go.Figure()
        fig_pressure.update_layout(
            title_text='<b>Pressure [hPa]</b>', title_x=0.5,
            # xaxis_title=f"<b>UTC{'+' if tim_ax >= 0 else ''}{tim_ax}</b>",
            width=self._WIDTH,
            height=self._HEIGHT,
            margin=self._MARGIN_DICT
            )
        fig_pressure.add_trace(go.Scatter(x=weather_hours, y=pressures))
        self.add_sun_marks(fig=fig_pressure)
        self._image_pressure_byte = fig_pressure.to_image(format="png")
        logger.info(f"Chart pressure done")

        # fwhm
        fig_fwhm = go.Figure()
        fig_fwhm.update_layout(
            title_text='<b>FWHM [arcsec]</b>', title_x=0.5,
            # xaxis_title=f"<b>UTC{'+' if tim_ax >= 0 else ''}{tim_ax}</b>",
            width=self._WIDTH,
            height=self._HEIGHT,
            margin=self._MARGIN_DICT,
            legend=dict(
                x=0.99,
                y=0.99,
                xanchor="right",
                yanchor="top",
                bgcolor="rgba(255,255,255,0.6)",
                font=dict(size=self._LEGEND_FONT_SIZE),
                borderwidth=0
            )
        )
        fig_fwhm.update_xaxes(
            range=[weather_hours[0], weather_hours[-1]]
        )
        fwhm_density = {}
        for _tel, _tel_dat in self._data_fwhm.items():
            fwhm = []
            hours = []

            try:
                color = _tel_dat['color']
            except (LookupError, ValueError, TypeError):
                color = '#A9A9A9'

            try:
                fwhm_data = _tel_dat['fwhm_data']
            except (LookupError, ValueError, TypeError):
                fwhm_data = []
            for fwhm_point in fwhm_data:
                try:
                    fwhm.append(fwhm_point.fwhm * fwhm_point.scale)
                    hours.append(fwhm_point.date)
                except (ValueError, TypeError):
                    pass
            alpha=0.2
            if _tel == 'jk15':
                alpha = 0.5
            fig_fwhm.add_trace(go.Scatter(
                x=hours,
                y=fwhm,
                mode="markers",
                name=_tel,
                marker=dict(
                    color=self.hex_to_rgba(hex_color=color, alpha=alpha),
                    size=4,
                    line=dict(
                        color=color,
                        width=0.5
                    )
                )
            ))
            fwhm_density[_tel] = {'color': color, 'values': fwhm}
        self.add_densities(fig=fig_fwhm, data=fwhm_density, start=weather_hours[0], end=weather_hours[-1],
                           mark_max=True)
        self.add_sun_marks(fig=fig_fwhm)
        self._image_fwhm_byte = fig_fwhm.to_image(format="png")
        logger.info(f"Chart fwhm done")

        # quality_qmap
        fig_quality_qmap = go.Figure()
        fig_quality_qmap.update_layout(
            title_text='<b>Quality [%]</b>', title_x=0.5,
            # xaxis_title=f"<b>UTC{'+' if tim_ax >= 0 else ''}{tim_ax}</b>",
            width=self._WIDTH,
            height=self._HEIGHT,
            margin=self._MARGIN_DICT,
            legend=dict(
                x=0.99,
                y=0.99,
                xanchor="right",
                yanchor="top",
                bgcolor="rgba(255,255,255,0.6)",
                font=dict(size=self._LEGEND_FONT_SIZE),
                borderwidth=0
            )
        )
        fig_quality_qmap.update_xaxes(
            range=[weather_hours[0], weather_hours[-1]]
        )
        quality_qmap_density = {}
        for _tel, _tel_dat in self._data_quality_qmap.items():
            quality_qmap = []
            hours = []

            try:
                color = _tel_dat['color']
            except (LookupError, ValueError, TypeError):
                color = '#A9A9A9'

            try:
                quality_qmap_data = _tel_dat['quality_qmap_data']
            except (LookupError, ValueError, TypeError):
                quality_qmap_data = []
            for quality_qmap_point in quality_qmap_data:
                try:
                    quality_qmap.append(quality_qmap_point.ratio_no_bkg_1 * 100)
                    hours.append(quality_qmap_point.date)
                except (ValueError, TypeError):
                    pass
            alpha=0.2
            if _tel == 'jk15':
                alpha = 0.5
            fig_quality_qmap.add_trace(go.Scatter(
                x=hours,
                y=quality_qmap,
                mode="markers",
                name=_tel,
                marker=dict(
                    color=self.hex_to_rgba(hex_color=color, alpha=alpha),
                    size=4,
                    line=dict(
                        color=color,
                        width=0.5
                    )
                )
            ))
            quality_qmap_density[_tel] = {'color': color, 'values': quality_qmap}
        self.add_densities(fig=fig_quality_qmap, data=quality_qmap_density, start=weather_hours[0],
                            end=weather_hours[-1])
        self.add_sun_marks(fig=fig_quality_qmap)
        self._image_quality_qmap_byte = fig_quality_qmap.to_image(format="png")
        logger.info(f"Chart quality done")

        # photometric zero
        fig_phot_zero = go.Figure()
        fig_phot_zero.update_layout(
            title_text='<b>Photometric Zero [mag]</b>', title_x=0.5,
            # xaxis_title=f"<b>UTC{'+' if tim_ax >= 0 else ''}{tim_ax}</b>",
            width=self._WIDTH,
            height=self._HEIGHT,
            margin=self._MARGIN_DICT,
            legend=dict(
                x=0.99,
                y=0.99,
                xanchor="right",
                yanchor="top",
                bgcolor="rgba(255,255,255,0.6)",
                font=dict(size=self._LEGEND_FONT_SIZE),
                borderwidth=0
            )
        )
        fig_phot_zero.update_xaxes(
            range=[weather_hours[0], weather_hours[-1]]
        )
        filter_color = {'V': 'green', 'B': 'blue', 'Ic': 'red', 'g': 'lightgreen', 'r': 'orange', 'i': 'brown'}
        # gaussian_filter1d(y_sorted, sigma=6),
        phot_zero_all = []
        hours_all = []
        for _tel, _tel_dat in self._data_phot_zero.items():

            phot_zero = []
            hours = []
            filters = []

            try:
                color = _tel_dat['color']
            except (LookupError, ValueError, TypeError):
                color = '#A9A9A9'

            try:
                phot_zero_data = _tel_dat['phot_zero_data']
                logger.info(f"For {_tel} zero monitor chart has {len(phot_zero_data)} points")
            except (LookupError, ValueError, TypeError):
                phot_zero_data = []
            for phot_zero_point in phot_zero_data:
                try:
                    filters.append(filter_color[phot_zero_point.filter_])
                    phot_zero.append(phot_zero_point.zero_point)
                    phot_zero_all.append(phot_zero_point.zero_point)
                    hours.append(phot_zero_point.date)
                    hours_all.append(phot_zero_point.date)
                except (ValueError, TypeError):
                    pass
            fig_phot_zero.add_trace(go.Scatter(
                x=hours,
                y=phot_zero,
                mode="markers",
                name=_tel,
                marker=dict(
                    color=self.hex_to_rgba(hex_color=color, alpha=0.5),
                    size=4,
                    line=dict(
                        color=filters,
                        width=0.5
                    )
                )
            ))
        phot_zero_all = np.asarray(phot_zero_all)
        hours_all = np.asarray(hours_all)
        rem_nan_phot_zero_all= ~np.isnan(phot_zero_all)
        phot_zero_all = phot_zero_all[rem_nan_phot_zero_all]
        hours_all = hours_all[rem_nan_phot_zero_all]
        idx = np.argsort(hours_all)
        phot_zero_all = phot_zero_all[idx]
        hours_all = hours_all[idx]
        avr = 3
        fig_phot_zero.add_trace(go.Scatter(
            x=hours_all,
            y=gaussian_filter1d(phot_zero_all, sigma=avr),
            name=f"{avr}σ avg.",
            mode="lines",
            line=dict(
                color='orange',
                width=2
            )
        ))
        self.add_sun_marks(fig=fig_phot_zero)
        self._image_phot_zero_byte = fig_phot_zero.to_image(format="png")
        logger.info(f"Chart photometric zero done")

        # clouds
        fig_clouds = go.Figure(layout_yaxis_range=[0, 100])
        fig_clouds.update_layout(
            title_text='<b>Clouds [% of sky]</b>', title_x=0.5,
            # xaxis_title=f"<b>UTC{'+' if tim_ax >= 0 else ''}{tim_ax}</b>",
            width=self._WIDTH,
            height=self._HEIGHT,
            margin=self._MARGIN_DICT,
            legend=dict(
                x=0.99,
                y=0.99,
                xanchor="right",
                yanchor="top",
                bgcolor="rgba(255,255,255,0.6)",
                font=dict(size=self._LEGEND_FONT_SIZE),
                borderwidth=0
            )
        )
        fig_clouds.update_xaxes(
            range=[weather_hours[0], weather_hours[-1]]
        )
        fig_clouds.update_yaxes(
            tickvals=[0, 50, 100]
        )
        clouds = sorted(self._data_clouds, key=lambda p: p.date)
        # split into segments on gaps between frames
        segments = []
        for clouds_point in clouds:
            if segments and clouds_point.date - segments[-1][-1].date <= self._CLOUDS_MAX_GAP:
                segments[-1].append(clouds_point)
            else:
                segments.append([clouds_point])
        for segment in segments:
            hours = [p.date for p in segment]
            for name, color, values in [('thin', self._CLOUDS_YELLOW_COLOR, [p.yellow * 100 for p in segment]),
                                        ('thick', self._CLOUDS_RED_COLOR, [p.red * 100 for p in segment])]:
                fig_clouds.add_trace(go.Scatter(
                    x=hours,
                    y=values,
                    name=name,
                    showlegend=False,
                    mode="lines",
                    fill="tozeroy",
                    fillcolor=self.hex_to_rgba(hex_color=color, alpha=0.6),
                    line=dict(
                        color=color,
                        width=0
                    )
                ))
        # legend as small squares, the legend of a filled area is a big bar
        for name, color in [('thin', self._CLOUDS_YELLOW_COLOR), ('thick', self._CLOUDS_RED_COLOR)]:
            fig_clouds.add_trace(go.Scatter(
                x=[None],
                y=[None],
                name=name,
                mode="markers",
                marker=dict(
                    symbol="square",
                    size=8,
                    color=self.hex_to_rgba(hex_color=color, alpha=0.6)
                )
            ))
        self.add_sun_marks(fig=fig_clouds)
        self._image_clouds_byte = fig_clouds.to_image(format="png")
        logger.info(f"Chart clouds done")

        # power
        # {'ts': [2025, 12, 29, 12, 0, 4, 954440], 'version': '3.2.1',
        # 'measurements': {'state_of_charge': 77, 'pv_power': 15549, 'battery_charge': 11161, 'battery_discharge': 0}}
        logger.info(f'Starting power plot, points: {len(self._data_power)}')
        fig_power = go.Figure()
        fig_power.update_layout(
            title_text='<b>Power</b>', title_x=0.5,
            # xaxis_title=f"<b>UTC{'+' if tim_ax >= 0 else ''}{tim_ax}</b>",
            width=self._WIDTH,
            height=self._HEIGHT,
            margin=self._MARGIN_DICT,
            legend=dict(
                x=0.99,
                y=0.99,
                xanchor="right",
                yanchor="top",
                bgcolor="rgba(255,255,255,0.4)",
                font=dict(size=self._LEGEND_FONT_SIZE),
                borderwidth=0
            )
        )

        state_of_charge = []
        solar_power = []
        power_consume = []
        hours = []

        for _pow_point in self._data_power:

            try:
                state_of_charge.append(_pow_point.state_of_charge)
                pv = _pow_point.pv_power
                if pv < 0:
                    pv = 0
                solar_power.append(pv)
                p_consume = _pow_point.battery_discharge + pv - _pow_point.battery_charge
                power_consume.append(p_consume)
                hours.append(_pow_point.date)
            except (ValueError, TypeError):
                pass

        fig_power.update_xaxes(
            range=[hours[0], hours[-1]]
        )

        fig_power.add_trace(go.Scatter(
            x=hours,
            y=state_of_charge,
            name=self._POWER['state_of_charge']['name'],
            mode="lines",
            yaxis="y",
            line=dict(
                color=self._POWER['state_of_charge']['color'],
                width=1
            )
        ))
        fig_power.add_trace(go.Scatter(
            x=hours,
            y=solar_power,
            name=self._POWER['solar_power']['name'],
            mode="lines",
            yaxis="y2",
            line=dict(
                color=self._POWER['solar_power']['color'],
                width=1
            )
        ))
        fig_power.add_trace(go.Scatter(
            x=hours,
            y=power_consume,
            name=self._POWER['power_consume']['name'],
            mode="lines",
            yaxis="y2",
            line=dict(
                # color=self._POWER['power_consume']['color'],
                color=self.hex_to_rgba(hex_color=self._POWER['power_consume']['color'], alpha=0.5),
                width=1,

            )
        ))

        fig_power.update_layout(
            xaxis=dict(),
            yaxis=dict(
                # title="Skala 1"
            ),
            yaxis2=dict(
                # title="Skala 2",
                overlaying="y",
                side="right"
            ),
        )
        self.add_sun_marks(fig=fig_power)
        self._image_power_byte = fig_power.to_image(format="png")
        logger.info(f"Chart power done")

        stop = datetime.datetime.now(datetime.timezone.utc)
        logger.info(f"Plots was created. Proces takes: {(stop - start).total_seconds()}")
