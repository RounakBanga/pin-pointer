/*
 * This program source code file is part of KiCad, a free EDA CAD application.
 *
 * Copyright The KiCad Developers, see AUTHORS.txt for contributors.
 *
 * This program is free software; you can redistribute it and/or modify it
 * under the terms of the GNU General Public License as published by the
 * Free Software Foundation; either version 3 of the License, or (at your
 * option) any later version.
 *
 * This program is distributed in the hope that it will be useful,
 * but WITHOUT ANY WARRANTY; without even the implied warranty of
 * MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the GNU
 * General Public License for more details.
 *
 * You should have received a copy of the GNU General Public License
 * along with this program.  If not, see <https://www.gnu.org/licenses/>.
 */

#ifndef PIN_POINTER_QUERY_H
#define PIN_POINTER_QUERY_H

#include <pin_pointer/engine/pp_anchors.h>
#include <pin_pointer/engine/pp_types.h>

#include <wx/string.h>

#include <optional>
#include <string>
#include <unordered_map>
#include <utility>
#include <vector>

class SCHEMATIC;
class SCH_PIN;
class SCH_SHEET_PATH;
class SCH_SYMBOL;

/**
 * Builds the engine's PP_QUERY for a hovered pin straight from the live schematic and its connection graph.
 *
 * This is the in-process counterpart of the offline "design graph" the model was trained on: for the hovered
 * chip pin it finds the net, the components already attached to it (with their role and value bucket), the
 * same for every other pin of the chip (for omission detection) and a summary of the rest of the board.
 */
class PIN_POINTER_QUERY_BUILDER
{
public:
    PIN_POINTER_QUERY_BUILDER( SCHEMATIC& aSchematic, const PP_ANCHORS& aAnchors, const wxString& aFileName );

    /**
     * @return the query for @a aPin, or std::nullopt when the pin does not belong to a known anchor chip
     *         (power symbols, passives and unlisted parts are not queried).
     */
    std::optional<PP_QUERY> Build( const SCH_PIN& aPin, const SCH_SHEET_PATH& aSheet ) const;

    /**
     * Forget everything cached from the schematic.  The builder keeps what it derived for each chip (nets, what
     * is attached to every pin) so that hovering from pin to pin only pays for it once; call this whenever the
     * schematic changes.
     */
    void Invalidate();

private:
    /// What is known about one chip (reference on one sheet) independent of which of its pins is hovered.
    struct CHIP_CONTEXT
    {
        std::vector<std::pair<std::string, std::vector<std::string>>> byPin;     ///< canonical pin -> labels
        std::unordered_map<const SCH_PIN*, std::vector<PP_ATTACHMENT>> pinAttachments;
        std::vector<std::pair<std::string, PP_CHIP_PART>> parts;   ///< every part on the chip, by reference, first-seen order
    };

    CHIP_CONTEXT buildChipContext( const SCH_SYMBOL& aChip, const std::string& aChipKey,
                                   const SCH_SHEET_PATH& aSheet ) const;

    SCHEMATIC&        m_schematic;
    const PP_ANCHORS& m_anchors;
    wxString          m_fileName;

    mutable std::unordered_map<std::string, CHIP_CONTEXT> m_chips;   ///< "ref@sheet path"
    mutable std::vector<PP_BOARD_PART>                    m_board;
    mutable bool                                          m_boardValid = false;
};

#endif // PIN_POINTER_QUERY_H
