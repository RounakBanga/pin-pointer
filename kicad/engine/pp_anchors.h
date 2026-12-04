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

#ifndef PP_ANCHORS_H
#define PP_ANCHORS_H

#include <map>
#include <optional>
#include <string>
#include <string_view>
#include <unordered_map>
#include <vector>

/**
 * Anchor chip resolution and pin canonicalisation (port of normalize/anchors.py).
 *
 * Maps raw KiCad symbols (lib_id / value / reference) and raw pin names to the canonical chip key,
 * chip family, pin key and pin-function classes the model was trained on.
 */
class PP_ANCHORS
{
public:
    struct CHIP
    {
        std::string                                      key;
        std::string                                      family;
        std::vector<std::string>                         aliases;
        std::map<std::string, std::string>               pinMap;
        std::map<std::string, std::vector<std::string>>  pinFunctions;
    };

    void AddChip( CHIP aChip );

    /// Rebuild the alias lookup once all chips are added (keeps Python's insertion-order semantics).
    void Finalize();

    /// Resolve a placed part to a chip key, or std::nullopt when it is not an anchor chip.
    std::optional<std::string> ResolveChip( std::string_view aLibId, std::string_view aValue,
                                            std::string_view aRef = {} ) const;

    std::string GetFamily( const std::string& aChipKey ) const;

    std::string CanonicalizePin( const std::string& aChipKey, std::string_view aPinName,
                                 std::string_view aPinNumber = {} ) const;

    std::vector<std::string> GetPinFunctions( const std::string& aChipKey, const std::string& aPinKey ) const;

    const std::vector<CHIP>& Chips() const { return m_chips; }

private:
    const CHIP* findChip( const std::string& aKey ) const;

    std::vector<CHIP>                                m_chips;
    std::vector<std::pair<std::string, std::string>> m_aliasOrder;   ///< (alias_lower, chip_key), insertion order
    std::unordered_map<std::string, size_t>          m_aliasIndex;   ///< alias_lower -> index in m_aliasOrder
};

#endif // PP_ANCHORS_H
