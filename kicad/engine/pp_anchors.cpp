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

#include "pp_anchors.h"
#include "pp_text.h"

void PP_ANCHORS::AddChip( CHIP aChip )
{
    m_chips.push_back( std::move( aChip ) );
}


void PP_ANCHORS::Finalize()
{
    m_aliasOrder.clear();
    m_aliasIndex.clear();

    auto put = [this]( const std::string& aAlias, const std::string& aKey )
    {
        std::string low = PP_TEXT::Lower( aAlias );
        auto        it = m_aliasIndex.find( low );

        if( it != m_aliasIndex.end() )
        {
            m_aliasOrder[it->second].second = aKey;   // later assignment overrides, position is kept
            return;
        }

        m_aliasIndex[low] = m_aliasOrder.size();
        m_aliasOrder.emplace_back( low, aKey );
    };

    for( const CHIP& chip : m_chips )
    {
        put( chip.key, chip.key );

        for( const std::string& alias : chip.aliases )
        {
            put( alias, chip.key );

            size_t colon = alias.find( ':' );

            if( colon != std::string::npos )
                put( alias.substr( colon + 1 ), chip.key );
        }
    }
}


const PP_ANCHORS::CHIP* PP_ANCHORS::findChip( const std::string& aKey ) const
{
    for( const CHIP& chip : m_chips )
    {
        if( chip.key == aKey )
            return &chip;
    }

    return nullptr;
}


std::optional<std::string> PP_ANCHORS::ResolveChip( std::string_view aLibId, std::string_view aValue,
                                                    std::string_view aRef ) const
{
    // Never match passives / connectors / test points as anchor ICs.
    if( !aRef.empty() )
    {
        std::string refUpper = PP_TEXT::Upper( aRef );

        for( const char* skip : { "R", "C", "L", "D", "J", "P", "SW", "TP", "MH", "FID", "Y", "F", "LED", "Q" } )
        {
            if( PP_TEXT::StartsWith( refUpper, skip ) && !PP_TEXT::StartsWith( refUpper, "RP" ) )
                return std::nullopt;
        }
    }

    std::vector<std::string> candidates = { std::string( aLibId ), std::string( aValue ) };
    size_t                   colon = aLibId.find( ':' );

    if( colon != std::string_view::npos )
        candidates.emplace_back( aLibId.substr( colon + 1 ) );

    for( const std::string& cand : candidates )
    {
        if( cand.empty() )
            continue;

        auto it = m_aliasIndex.find( PP_TEXT::Lower( PP_TEXT::Strip( cand ) ) );

        if( it != m_aliasIndex.end() )
            return m_aliasOrder[it->second].second;
    }

    // Substring fallback for variants such as ESP32-WROOM-32D-N4.
    std::string combined = PP_TEXT::Lower( std::string( aLibId ) + " " + std::string( aValue ) );

    for( const auto& [aliasLower, chipKey] : m_aliasOrder )
    {
        if( aliasLower.size() >= 6 && PP_TEXT::Contains( combined, aliasLower ) )
            return chipKey;
    }

    return std::nullopt;
}


std::string PP_ANCHORS::GetFamily( const std::string& aChipKey ) const
{
    const CHIP* chip = findChip( aChipKey );
    return chip && !chip->family.empty() ? chip->family : aChipKey;
}


std::string PP_ANCHORS::CanonicalizePin( const std::string& aChipKey, std::string_view aPinName,
                                         std::string_view aPinNumber ) const
{
    const CHIP* chip = findChip( aChipKey );
    std::string raw = PP_TEXT::Strip( aPinName );

    if( chip )
    {
        auto mapped = chip->pinMap.find( raw );

        if( mapped != chip->pinMap.end() )
            return mapped->second;
    }

    // Strip KiCad overbar ~{...}
    std::string clean = PP_TEXT::ReplaceAll( PP_TEXT::ReplaceAll( raw, "~{", "" ), "}", "" );

    if( chip )
    {
        auto mapped = chip->pinMap.find( clean );

        if( mapped != chip->pinMap.end() )
            return mapped->second;

        // Slash-separated names such as "IO25/DAC1"
        if( clean.find( '/' ) != std::string::npos )
        {
            for( std::string seg : PP_TEXT::Split( clean, '/' ) )
            {
                seg = PP_TEXT::Strip( seg );

                auto m2 = chip->pinMap.find( seg );

                if( m2 != chip->pinMap.end() )
                    return m2->second;

                if( chip->pinFunctions.count( seg ) )
                    return seg;
            }
        }

        if( chip->pinFunctions.count( clean ) )
            return clean;
    }

    return !clean.empty() ? clean : std::string( aPinNumber );
}


std::vector<std::string> PP_ANCHORS::GetPinFunctions( const std::string& aChipKey,
                                                      const std::string& aPinKey ) const
{
    if( const CHIP* chip = findChip( aChipKey ) )
    {
        auto it = chip->pinFunctions.find( aPinKey );

        if( it != chip->pinFunctions.end() && !it->second.empty() )
            return it->second;
    }

    std::string upper = PP_TEXT::Upper( aPinKey );

    if( PP_TEXT::StartsWith( upper, "GND" ) || upper == "VSS" )
        return { "ground" };

    if( upper == "3V3" || upper == "VCC" || upper == "VDD" || upper == "AVCC" || upper == "VOUT" )
        return { "power_out" };

    if( PP_TEXT::StartsWith( upper, "GPIO" ) || PP_TEXT::StartsWith( upper, "GP" ) )
        return { "gpio" };

    return { "unspecified" };
}
