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

#ifndef PP_HINTS_H
#define PP_HINTS_H

#include "pp_types.h"

#include <string>
#include <string_view>
#include <vector>

/**
 * Deterministic hashed character-n-gram text embedding ("hashed_ngram_v1").
 *
 * Byte-for-byte identical to src/pinpointer/features/hashed_hints.py: FNV-1a over 3..5-byte windows of
 * " word " tokens, signed into DIM buckets, L2-normalised. No model weights, no network.
 */
namespace PP_HINTS
{
constexpr int DIM = 256;

/// Concatenate the usable hint strings into one query string (HintEmbedder.hints_to_text).
std::string HintsToText( const std::vector<PP_HINT>& aHints );

/// Embedding of arbitrary text; the zero vector for text without usable characters.
std::vector<double> Embed( std::string_view aText, int aDim = DIM );

/// Cosine similarity, 0 when either vector has zero norm or the sizes differ.
double Cosine( const std::vector<double>& aA, const std::vector<double>& aB );
} // namespace PP_HINTS

#endif // PP_HINTS_H
