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

#ifndef PP_RULES_H
#define PP_RULES_H

#include "pp_types.h"

#include <map>
#include <optional>
#include <string>
#include <vector>

class PP_STAGE1;

/**
 * Datasheet constraints and expected attachments per anchor chip (port of rules/engine.py and
 * omission/detector.py). Rules never invent suggestions: they filter, annotate or flag.
 */
class PP_RULES
{
public:
    struct CONSTRAINT
    {
        std::string              pin;
        std::string              type;
        std::string              description;
        std::vector<std::string> aliases;   ///< other names symbol libraries give the pin
    };

    struct EXPECTED
    {
        std::string            pin;
        std::string            attachment;
        std::string            description;
        std::optional<double>  prevalenceExpected;
        std::string            severity = "warning";
        std::vector<std::string> aliases;
    };

    struct CHIP_RULES
    {
        std::vector<CONSTRAINT> constraints;
        std::vector<EXPECTED>   expected;
    };

    struct CHECK
    {
        bool                     ok = true;
        std::vector<std::string> notes;
        bool                     filterOut = false;
    };

    void SetChip( const std::string& aChipKey, CHIP_RULES aRules );

    CHECK CheckPinConstraints( const std::string& aChipKey, const std::string& aPinKey,
                               const std::string& aLabel ) const;

    /// Why nothing at all should be connected to this pin (empty for an ordinary pin).
    std::vector<std::string> PinWarnings( const std::string& aChipKey, const std::string& aPinKey ) const;

    /// Drop candidates that violate hard constraints and attach the constraint notes.
    std::vector<PP_CANDIDATE> FilterAndAnnotate( const std::string& aChipKey, const std::string& aPinKey,
                                                 const std::vector<PP_CANDIDATE>& aCandidates ) const;

    /// Missing expected attachments on one chip: datasheet rules plus data-driven prevalence (Stage 1).
    std::vector<PP_FLAG> DetectOmissions( const std::string& aChipKey, const std::string& aChipRef,
                                          const std::vector<std::pair<std::string, std::vector<std::string>>>& aAttachmentsByPin,
                                          const PP_STAGE1* aStage1, double aTau = 0.80, int aNMin = 50 ) const;

private:
    std::map<std::string, CHIP_RULES> m_chips;
};

#endif // PP_RULES_H
