import base64
from io import BytesIO
import qrcode
def qr_data_url(value):
    image = qrcode.make(value)
    buffer = BytesIO(); image.save(buffer, format="PNG")
    return "data:image/png;base64," + base64.b64encode(buffer.getvalue()).decode("ascii")
