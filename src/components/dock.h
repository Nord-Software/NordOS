#pragma once

#include <memory>
#include "ui/view.h"

namespace nord::shell {

std::unique_ptr<ui::View> createDockPreview();

}
