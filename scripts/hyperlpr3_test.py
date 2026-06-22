import os.path

import cv2
import hyperlpr3 as lpr3

from utils.general_utils import get_project_base_directory

catcher = lpr3.LicensePlateCatcher()
image = cv2.imread(os.path.join(get_project_base_directory(), "asserts", "test_image.jpg"))
print(catcher(image))