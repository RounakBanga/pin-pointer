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

#ifndef PP_STAGE1_H
#define PP_STAGE1_H

#include "pp_types.h"

#include <set>
#include <string>
#include <unordered_map>
#include <vector>

/**
 * Stage 1: design-level co-occurrence counts with a four-level backoff (port of stage1/shortlist.py).
 *
 *   (chip, pin) -> (chip, function) -> (family, function) -> (function)
 */
class PP_STAGE1
{
public:
    struct LABEL_COUNT
    {
        std::string label;
        int         count;
    };

    struct TABLE
    {
        std::vector<LABEL_COUNT> counts;   ///< most_common() order, ties in insertion order
        int                      denom = 0;
    };

    /// Prevalence of one label on one chip pin (omission detection).
    struct PREVALENCE
    {
        std::string label;
        double      prevalence;
        int         n;
        int         denominator;
    };

    void SetParams( int aShortlistSize, int aNMin, int aNAbstain );

    /// aLevel: 0 chip+pin, 1 chip+function, 2 family+function, 3 function. aKey uses '\x1f' as separator.
    void AddTable( int aLevel, const std::string& aKey, TABLE aTable );

    /// Ranked candidates, or an empty list when the model abstains.
    std::vector<PP_CANDIDATE> Predict( const std::string& aChipKey, const std::string& aChipFamily,
                                       const std::string& aPinKey, const std::vector<std::string>& aPinFunctions,
                                       const std::set<std::string>& aExclude = {} ) const;

    /// All (chip, pin) tables in training insertion order, for omission detection.
    const std::vector<std::string>& ChipPinKeys() const { return m_chipPinOrder; }
    const TABLE*                    FindTable( int aLevel, const std::string& aKey ) const;

    int ShortlistSize() const { return m_shortlistSize; }

    static std::string Key( const std::string& aA, const std::string& aB ) { return aA + '\x1f' + aB; }

private:
    int m_shortlistSize = 20;
    int m_nMin = 20;
    int m_nAbstain = 30;

    std::unordered_map<std::string, TABLE> m_tables[4];
    std::vector<std::string>               m_chipPinOrder;
};

#endif // PP_STAGE1_H
