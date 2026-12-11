import asyncio
import datetime
import logging
from contextlib import aclosing
from typing import List, Optional

from halina.date_utils import DateUtils
from halina.email_rapport.data_collector_classes.clouds_point import CloudsPoint
from halina.nats_stream_reader import read_all_records
from configuration import GlobalConfig


logger = logging.getLogger(__name__.rsplit('.')[-1])


class CloudsDataCollector:
    """
    Clouds from the allsky camera (allsky_overwatch), one message per frame (~2.4 min at night).
    """

    def __init__(self):
        self._clouds_stream: str = f"data.overwatch.oca.allsky.clouds"
        self._malformed_record: int = 0
        self.data_clouds: List[CloudsPoint] = []

    async def collect_data(self):
        logger.info(f"Start reading data from stream: {self._clouds_stream}")
        coros = [self._read_data_from_clouds_stream()]
        await asyncio.gather(*coros, return_exceptions=True)
        logger.info(f"Finished reading data from stream {self._clouds_stream}")

    async def _read_data_from_clouds_stream(self):
        stream = self._clouds_stream
        offset_hours = GlobalConfig.get(GlobalConfig.CHARTS_UTC_OFFSET_HOURS)
        yesterday_midday = DateUtils.yesterday_midday_utc_tz() + datetime.timedelta(hours=offset_hours)
        today_midday = DateUtils.today_midday_utc_tz() + datetime.timedelta(hours=offset_hours)
        try:
            async with aclosing(read_all_records(stream, start_time=yesterday_midday)) as records:
                async for data, meta in records:
                    point = CloudsDataCollector._get_point(data=data)
                    if point is None:
                        logger.debug(f"Record from {stream} is malformed")
                        self._malformed_record += 1
                        continue
                    if point.date < yesterday_midday:
                        continue
                    if point.date > today_midday:
                        break
                    self.data_clouds.append(point)
                    await asyncio.sleep(0)
        finally:
            logger.info(f'Clouds data records: {len(self.data_clouds)}')

    @staticmethod
    def _get_point(data: dict) -> Optional[CloudsPoint]:
        try:
            date = datetime.datetime.fromisoformat(data['time'])
            if date.tzinfo is None:
                date = date.replace(tzinfo=datetime.timezone.utc)
            marks = data.get('marks') or {}
            if data.get('twilight'):
                # Sun above -18 deg, clouds are not measured
                return CloudsPoint(date=date, state='twilight', yellow=0.0, red=0.0)
            state = str(data['state'])
            if data.get('veil') and state == 'thin':
                state = 'veil'
            return CloudsPoint(date=date, state=state, yellow=float(marks.get('yellow') or 0.0),
                               red=float(marks.get('red') or 0.0))
        except (LookupError, ValueError, TypeError, AttributeError):
            return None
