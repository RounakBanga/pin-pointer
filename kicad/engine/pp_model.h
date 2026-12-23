/*
 * This program source code file is part of KiCad, a free EDA CAD application.
 *
 * Copyright The KiCad Developers, see AUTHORS.txt for contributors.
 *
 * This program is free software: you can redistribute it and/or modify it
 * under the terms of the GNU General Public License as published by the
 * Free Software Foundation, either version 3 of the License, or (at your
 * option) any later version.
 *
 * This program is distributed in the hope that it will be useful, but
 * WITHOUT ANY WARRANTY; without even the implied warranty of
 * MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the GNU
 * General Public License for more details.
 *
 * You should have received a copy of the GNU General Public License along
 * with this program.  If not, see <http://www.gnu.org/licenses/>.
 */

#ifndef PP_MODEL_H
#define PP_MODEL_H

#include "pp_anchors.h"
#include "pp_booster.h"
#include "pp_rules.h"
#include "pp_stage1.h"

#include <memory>
#include <set>
#include <string>
#include <unordered_map>
#include <vector>

/**
 * The complete, immutable Pin-Pointer model: anchors, datasheet rules, suggestion filters, Stage 1 count
 * tables, the Stage 2 tree ensemble and (optionally) name-hint profiles. Loaded from one versioned JSON file
 * written by src/pinpointer/export/export_model.py.
 */
class PP_MODEL
{
public:
    static constexpr int FORMAT_VERSION = 2;

    /// Load from a file; returns nullptr and fills aError on failure.
    static std::unique_ptr<PP_MODEL> LoadFile( const std::string& aPath, std::string* aError );
    static std::unique_ptr<PP_MODEL> LoadString( const std::string& aJson, std::string* aError );

    PP_ANCHORS anchors;
    PP_RULES   rules;
    PP_STAGE1  stage1;
    PP_BOOSTER booster;
    bool       hasBooster = false;

    std::vector<std::string> featureNames;
    std::vector<std::string> contextVocab;   ///< family:role bag of the cross-pin context features (empty: model has none)
    int                      contextMinParts = 0;   ///< use the context ranker only once the chip carries this many parts

    std::set<std::string> suppressLabels;
    std::set<std::string> connectorFriendlyFunctions;
    int                   maxPerFamilyRole = 1;

    std::string                                         hintsKind = "none";
    int                                                 hintsDim = 0;
    std::unordered_map<std::string, std::vector<double>> hintProfiles;
    std::unordered_map<std::string, std::vector<double>> hintDescriptions;

    std::string name;
};

#endif // PP_MODEL_H
