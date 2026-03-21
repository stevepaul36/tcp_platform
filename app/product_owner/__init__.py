from flask import Blueprint
product_owner_bp = Blueprint('product_owner', __name__)
from . import routes  # noqa
