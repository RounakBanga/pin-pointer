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

#ifndef PIN_POINTER_PLACER_H
#define PIN_POINTER_PLACER_H

#include <pin_pointer/engine/pp_types.h>

#include <wx/string.h>

#include <memory>
#include <string>
#include <vector>

class SCH_EDIT_FRAME;
class SCH_ITEM;
class SCH_PIN;

/**
 * The schematic items that realise one suggestion: the part, its wires, an optional power symbol and a junction.
 *
 * Nothing in here is on the schematic yet.  The items can be shown as a ghost on the canvas, and they are
 * handed to the schematic in one commit when the suggestion is accepted.
 */
struct PIN_POINTER_PLACEMENT
{
    PIN_POINTER_PLACEMENT();
    ~PIN_POINTER_PLACEMENT();

    std::vector<std::unique_ptr<SCH_ITEM>> items;    ///< symbol first, then power symbol, wires, junction
    std::vector<wxString>                   newRefs; ///< references of the new parts, power symbols excluded
    std::vector<SCH_ITEM*> removals;                 ///< a no-connect flag on the pin goes away with the wiring
    wxString                                summary; ///< "R5 (10k) on U1.EN"
};

/**
 * Turns a suggestion ("pull-up resistor 4.7k-10k on U1.EN") into schematic items next to the hovered pin.
 *
 * The geometry comes from the real library symbol: where its pins are decides how it is placed and which pin is
 * wired to the chip, so any symbol the libraries provide works.  The placement rules follow the reference
 * implementation (side away from the chip, the 4 x 5 offset search, rails by role, lowest free reference).
 */
class PIN_POINTER_PLACER
{
public:
    explicit PIN_POINTER_PLACER( SCH_EDIT_FRAME* aFrame );

    /**
     * Build the items for @a aSuggestion on @a aTarget without touching the schematic.
     *
     * @param aWhyNot receives a short reason when nullptr is returned (symbol not in the libraries ...).
     */
    std::unique_ptr<PIN_POINTER_PLACEMENT> Plan( const SCH_PIN& aTarget, const PP_SUGGESTION& aSuggestion,
                                                 wxString* aWhyNot = nullptr ) const;

    /// A bare power symbol on a pin (the ground pins of a chip).
    std::unique_ptr<PIN_POINTER_PLACEMENT> PlanPower( const SCH_PIN& aTarget, const std::string& aRail,
                                                      wxString* aWhyNot = nullptr ) const;

    /// True when the pin's net already carries a power symbol.
    bool IsPowered( const SCH_PIN& aPin ) const;

    /// Add every item of @a aPlan to the current sheet as ONE undoable step; @a aPlan is empty afterwards.
    bool Commit( PIN_POINTER_PLACEMENT& aPlan ) const;

private:
    SCH_EDIT_FRAME* m_frame;
};

#endif // PIN_POINTER_PLACER_H
