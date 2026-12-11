# SPDX-License-Identifier: MIT
from .nodes import SaveImageAnimastorReference

NODE_CLASS_MAPPINGS = {"SaveImageAnimastorReference": SaveImageAnimastorReference}
NODE_DISPLAY_NAME_MAPPINGS = {"SaveImageAnimastorReference": "Save Image (Animastor image reference)"}

__all__ = ["NODE_CLASS_MAPPINGS", "NODE_DISPLAY_NAME_MAPPINGS"]
