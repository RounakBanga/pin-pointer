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

#ifndef PP_TYPES_H
#define PP_TYPES_H

#include <string>
#include <vector>
#include <map>
#include <optional>

/**
 * Pin-Pointer engine data types. The engine is pure C++20 (no wx, no KiCad item classes) so it can be
 * unit tested headlessly and fed either from KiCad's live connectivity graph or from test fixtures.
 */

/// One hint string found in the schematic (filename, sheet name, title block, net label, ...).
struct PP_HINT
{
    std::string kind;
    std::string text;
};

/// A component already attached to the net of the queried pin.
struct PP_ATTACHMENT
{
    std::string label;   ///< family:role[:value_bucket] or part_key:role
    std::string role;
    std::string family;
    std::string ref;     ///< reference of the attached part (empty when unknown)
};

/// One part attached to any pin of the queried chip (cross-pin context of the ranker).
struct PP_CHIP_PART
{
    std::string label;                  ///< label of the part (first seen)
    std::vector<std::string> pins;      ///< canonical keys of the chip pins it touches
    std::vector<std::string> funcs;     ///< first function of each of those pins (distinct)
};

/// A non-power, non-stoplist part of the design (global-context features).
struct PP_BOARD_PART
{
    std::string family;
    std::string value;
    std::string libId;
};

/// Everything the ranking model needs to know about one hovered anchor-chip pin.
struct PP_QUERY
{
    std::string chipRef;
    std::string chipKey;
    std::string chipFamily;
    std::string pinKey;                          ///< canonical pin key
    std::vector<std::string> pinFunctions;
    std::vector<PP_ATTACHMENT> netAttachments;   ///< what is already on this pin's net
    std::vector<PP_BOARD_PART> boardParts;
    std::vector<PP_HINT> hints;
    /// Every part already attached to the chip, once each; read by models that carry a context vocabulary.
    std::vector<PP_CHIP_PART> chipParts;
    /// pin_key -> labels already attached, for the whole chip (omission detection)
    std::vector<std::pair<std::string, std::vector<std::string>>> attachmentsByPin;
    std::string fileName;
};

struct PP_CONSTRAINTS
{
    bool ok = true;
    std::vector<std::string> notes;
};

/// One ranked candidate (Stage 1 statistics, optional Stage 2 score, rule annotations).
struct PP_CANDIDATE
{
    std::string label;
    double      pSeen = 0.0;
    int         nSupport = 0;
    int         nDenominator = 0;
    int         backoffLevel = 3;
    std::string backoffName;
    int         rank = 0;
    bool        hasRerank = false;
    double      rerankScore = 0.0;
    PP_CONSTRAINTS constraints;
};

struct PP_REASON
{
    std::string type;   ///< "stats" or "rule"
    std::string text;
};

struct PP_SUGGESTION
{
    int         rank = 0;
    PP_CANDIDATE cand;
    std::string partOrFamily;
    std::string role;
    std::string valueBucket;
    std::string wiring;
    std::vector<PP_REASON> reasons;
};

struct PP_FLAG
{
    std::string type = "omission";
    std::string chipRef;
    std::string chipKey;
    std::string pin;
    std::string expected;
    std::string description;
    std::optional<double> prevalence;
    std::optional<int>    n;
    std::string severity;
    std::string source;
};

struct PP_RESULT
{
    std::string chipRef;
    std::string chipKey;
    std::string pin;
    std::vector<std::string> functions;
    bool        abstain = false;
    std::vector<PP_SUGGESTION> top3;
    std::vector<PP_FLAG> flags;
    std::vector<std::string> pinWarnings;   ///< why nothing should be connected here (flash pins)
    bool        contextRanked = false;      ///< the order reflects the other parts on the sheet
    double      latencyMs = 0.0;
};

#endif // PP_TYPES_H
