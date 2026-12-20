import base64
import io
from PIL import Image

def photo():
    buf = io.BytesIO()
    Image.new("RGB",(80,80),"blue").save(buf,"PNG")
    return base64.b64encode(buf.getvalue()).decode()


TB = "https://item.taobao.com/item.htm?id=123"
ALI = "https://detail.1688.com/offer/456.html"
