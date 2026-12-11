import dataclasses
import datetime


@dataclasses.dataclass
class CloudsPoint:
    date: datetime.datetime
    state: str  # clear / thin / veil / cloudy / overcast / twilight
    yellow: float  # share of the sky above 30 deg under yellow marks (cirrus, semi-transparent or uncertain cloud)
    red: float  # share of the sky above 30 deg under red marks (cloud that hides everything)
