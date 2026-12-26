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

#include "pp_rules.h"
#include "pp_stage1.h"
#include "pp_text.h"

#include <algorithm>
#include <cmath>
#include <set>

namespace
{
std::string roleOf( const std::string& aLabel )
{
    std::vector<std::string> parts = PP_TEXT::Split( aLabel, ':' );
    return aLabel.find( ':' ) != std::string::npos && parts.size() > 1 ? parts[1] : std::string();
}

/// Python round(x, 3) for non-negative values.
double round3( double aValue )
{
    return std::nearbyint( aValue * 1000.0 ) / 1000.0;
}

bool isSatisfied( const std::string& aExpected, const std::vector<std::string>& aExisting )
{
    if( std::find( aExisting.begin(), aExisting.end(), aExpected ) != aExisting.end() )
        return true;

    std::vector<std::string> expParts = PP_TEXT::Split( aExpected, ':' );

    if( expParts.size() >= 2 )
    {
        std::string expPrefix = expParts[0] + ":" + expParts[1];

        for( const std::string& ex : aExisting )
        {
            std::vector<std::string> exParts = PP_TEXT::Split( ex, ':' );

            if( exParts.size() >= 2 && exParts[0] + ":" + exParts[1] == expPrefix )
                return true;
        }
    }

    return false;
}
bool namesPin( const std::string& aPin, const std::vector<std::string>& aAliases, const std::string& aPinKey )
{
    return aPin == aPinKey || std::find( aAliases.begin(), aAliases.end(), aPinKey ) != aAliases.end();
}
} // namespace


void PP_RULES::SetChip( const std::string& aChipKey, CHIP_RULES aRules )
{
    m_chips[aChipKey] = std::move( aRules );
}


PP_RULES::CHECK PP_RULES::CheckPinConstraints( const std::string& aChipKey, const std::string& aPinKey,
                                               const std::string& aLabel ) const
{
    CHECK result;
    auto  it = m_chips.find( aChipKey );

    if( it == m_chips.end() )
        return result;

    std::string role = roleOf( aLabel );

    for( const CONSTRAINT& rule : it->second.constraints )
    {
        if( !namesPin( rule.pin, rule.aliases, aPinKey ) )
            continue;

        std::string desc = rule.description.empty() ? rule.type : rule.description;

        if( rule.type == "input_only" )
        {
            result.notes.push_back( "datasheet: " + desc );

            if( role == "indicator" || role == "clock_source"
                || PP_TEXT::Contains( PP_TEXT::Lower( aLabel ), "output" ) )
            {
                result.ok = false;
                result.filterOut = true;
            }
        }
        else if( rule.type == "flash_reserved" )
        {
            result.notes.push_back( "WARNING: " + desc );
            result.ok = false;
            result.filterOut = true;
        }
        else if( rule.type == "strapping" )
        {
            result.notes.push_back( "strapping pin: " + desc );
        }
        else if( rule.type == "swd_reserved" )
        {
            result.notes.push_back( "SWD debug pin: " + desc );
        }
    }

    return result;
}


std::string PP_RULES::EssentialsSource( const std::string& aChipKey ) const
{
    auto it = m_chips.find( aChipKey );
    return it == m_chips.end() ? std::string() : it->second.essentialsSource;
}


std::vector<PP_NEED> PP_RULES::Essentials( const std::string& aChipKey, const std::vector<PP_PIN_FACTS>& aPins ) const
{
    std::vector<PP_NEED> needs;
    auto                 chip = m_chips.find( aChipKey );

    if( chip == m_chips.end() )
        return needs;

    auto familyRole = []( const std::string& aLabel )
    {
        std::vector<std::string> parts = PP_TEXT::Split( aLabel, ':' );
        return parts.size() > 1 ? parts[0] + ":" + parts[1] : parts[0];
    };

    auto named = []( const ESSENTIAL& aItem, const PP_PIN_FACTS& aPin )
    {
        return std::find( aItem.pins.begin(), aItem.pins.end(), aPin.pinKey ) != aItem.pins.end()
               || std::find( aItem.pins.begin(), aItem.pins.end(), aPin.name ) != aItem.pins.end();
    };

    const std::vector<ESSENTIAL>& items = chip->second.essentials;

    for( const ESSENTIAL& item : items )
    {
        // Two capacitors of different size on one pin are two needs: match the size then, only the kind otherwise.
        bool sized = false;

        for( const ESSENTIAL& other : items )
        {
            sized = sized || ( &other != &item && other.pins == item.pins && !other.label.empty()
                               && familyRole( other.label ) == familyRole( item.label ) );
        }

        auto has = [&]( const PP_PIN_FACTS& aPin )
        {
            if( !item.power.empty() )
                return aPin.powered;

            for( const std::string& label : aPin.netLabels )
            {
                if( sized ? label == item.label : familyRole( label ) == familyRole( item.label ) )
                    return true;
            }

            return false;
        };

        std::vector<size_t> pins;

        for( size_t i = 0; i < aPins.size(); ++i )
        {
            if( named( item, aPins[i] ) )
                pins.push_back( i );
        }

        if( pins.empty() )
            continue;

        const bool everyPin = item.perPin || !item.power.empty();

        if( !everyPin && std::any_of( pins.begin(), pins.end(), [&]( size_t i ) { return has( aPins[i] ); } ) )
            continue;

        for( size_t i : pins )
        {
            if( !everyPin || !has( aPins[i] ) )
            {
                needs.push_back( { i, item.label, item.value, item.power.empty() ? item.rail : item.power, item.why } );

                if( !everyPin )
                    break;
            }
        }
    }

    return needs;
}


std::vector<std::string> PP_RULES::PinWarnings( const std::string& aChipKey, const std::string& aPinKey ) const
{
    std::vector<std::string> warnings;
    auto                     it = m_chips.find( aChipKey );

    if( it == m_chips.end() )
        return warnings;

    for( const CONSTRAINT& rule : it->second.constraints )
    {
        if( rule.type == "flash_reserved" && namesPin( rule.pin, rule.aliases, aPinKey ) )
            warnings.push_back( rule.description.empty() ? rule.type : rule.description );
    }

    return warnings;
}


std::vector<PP_CANDIDATE> PP_RULES::FilterAndAnnotate( const std::string& aChipKey, const std::string& aPinKey,
                                                       const std::vector<PP_CANDIDATE>& aCandidates ) const
{
    std::vector<PP_CANDIDATE> kept;

    for( const PP_CANDIDATE& cand : aCandidates )
    {
        CHECK res = CheckPinConstraints( aChipKey, aPinKey, cand.label );

        if( res.filterOut )
            continue;

        PP_CANDIDATE copy = cand;
        copy.constraints.ok = res.ok;
        copy.constraints.notes = res.notes;
        kept.push_back( std::move( copy ) );
    }

    return kept;
}


std::vector<PP_FLAG> PP_RULES::DetectOmissions(
        const std::string& aChipKey, const std::string& aChipRef,
        const std::vector<std::pair<std::string, std::vector<std::string>>>& aAttachmentsByPin,
        const PP_STAGE1* aStage1, double aTau, int aNMin ) const
{
    std::vector<PP_FLAG>                      flags;
    std::set<std::pair<std::string, std::string>> seen;

    auto existingFor = [&]( const std::string& aPin ) -> const std::vector<std::string>&
    {
        static const std::vector<std::string> none;

        for( const auto& [pin, labels] : aAttachmentsByPin )
        {
            if( pin == aPin )
                return labels;
        }

        return none;
    };

    // 1. Datasheet rules
    auto chip = m_chips.find( aChipKey );

    if( chip != m_chips.end() )
    {
        for( const EXPECTED& exp : chip->second.expected )
        {
            if( exp.pin.empty() || exp.attachment.empty() )
                continue;

            std::vector<std::string> existing = existingFor( exp.pin );

            for( const std::string& alias : exp.aliases )
            {
                const std::vector<std::string>& more = existingFor( alias );
                existing.insert( existing.end(), more.begin(), more.end() );
            }

            if( isSatisfied( exp.attachment, existing ) )
                continue;

            seen.insert( { exp.pin, exp.attachment } );

            PP_FLAG f;
            f.chipRef = aChipRef;
            f.chipKey = aChipKey;
            f.pin = exp.pin;
            f.expected = exp.attachment;
            f.description = exp.description.empty() ? "Expected " + exp.attachment + " on " + exp.pin : exp.description;
            f.prevalence = exp.prevalenceExpected;
            f.severity = exp.severity;
            f.source = "datasheet";
            flags.push_back( std::move( f ) );
        }
    }

    // 2. Data-driven omissions
    if( aStage1 )
    {
        for( const std::string& key : aStage1->ChipPinKeys() )
        {
            size_t sep = key.find( '\x1f' );
            std::string cKey = key.substr( 0, sep );
            std::string pKey = key.substr( sep + 1 );

            if( cKey != aChipKey )
                continue;

            const PP_STAGE1::TABLE* table = aStage1->FindTable( 0, key );

            if( !table || table->denom < aNMin )
                continue;

            const std::vector<std::string>& existing = existingFor( pKey );
            int                             taken = 0;

            for( const PP_STAGE1::LABEL_COUNT& lc : table->counts )
            {
                if( taken++ >= 5 )
                    break;

                double prev = static_cast<double>( lc.count ) / table->denom;

                if( prev < aTau || lc.count < aNMin )
                    continue;

                if( isSatisfied( lc.label, existing ) )
                    continue;

                if( seen.count( { pKey, lc.label } ) )
                {
                    for( PP_FLAG& fl : flags )
                    {
                        if( fl.pin == pKey && fl.expected == lc.label )
                        {
                            fl.prevalence = round3( prev );
                            fl.n = lc.count;
                            fl.source = "data+datasheet";
                        }
                    }

                    continue;
                }

                seen.insert( { pKey, lc.label } );

                PP_FLAG f;
                f.chipRef = aChipRef;
                f.chipKey = aChipKey;
                f.pin = pKey;
                f.expected = lc.label;
                f.description = lc.label + " seen in " + std::to_string( static_cast<long>( std::nearbyint( prev * 100 ) ) )
                                + "% of designs (n=" + std::to_string( lc.count ) + ")";
                f.prevalence = round3( prev );
                f.n = lc.count;
                f.severity = "info";
                f.source = "data";
                flags.push_back( std::move( f ) );
            }
        }
    }

    return flags;
}
