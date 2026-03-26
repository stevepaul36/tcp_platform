"""contributions Blueprint."""
from flask import Blueprint

contributions_bp = Blueprint('contributions', __name__)

from . import routes  # noqa
